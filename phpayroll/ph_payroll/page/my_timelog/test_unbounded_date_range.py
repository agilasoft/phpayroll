# -*- coding: utf-8 -*-
"""Spec tests for the My Timelog date-range denial of service.

Any signed-in user can call the whitelisted methods. A range longer than one
month (or an inverted range) must be rejected with frappe.ValidationError
before any database read or error-log write. A single pay period must still
run.

These tests fail while that check is missing.

Run:
  python -m unittest phpayroll.ph_payroll.page.my_timelog.test_unbounded_date_range
"""

from __future__ import unicode_literals

import sys
import types
import unittest
from datetime import datetime as real_datetime


class ValidationError(Exception):
	"""Stand-in for frappe.ValidationError (frappe/exceptions.py)."""

	http_status_code = 417


class RecordingDB(object):
	def __init__(self):
		self.calls = []

	def get_value(self, doctype, filters, fieldname, as_dict=False):
		self.calls.append(("get_value", doctype, dict(filters), fieldname, as_dict))
		return None

	def count(self, doctype, filters):
		self.calls.append(("count", doctype, dict(filters)))
		return 0


class FrappeStub(object):
	def __init__(self):
		self.db = RecordingDB()
		self.log_calls = []
		self.session = types.SimpleNamespace(user="employee@example.com")
		self.ValidationError = ValidationError
		self.module = types.ModuleType("frappe")
		self.module.db = self.db
		self.module.session = self.session
		self.module.ValidationError = ValidationError
		self.module._ = lambda message, *args, **kwargs: message
		self.module.throw = self.throw
		self.module.log_error = self.log_error
		self.module.whitelist = self.whitelist
		self.module.get_roles = lambda user=None: ["All", "Employee"]

	def throw(self, msg, exc=ValidationError, **kwargs):
		# frappe.utils.messages.throw defaults to frappe.ValidationError and
		# msgprint raises that class with the message.
		if isinstance(exc, type) and issubclass(exc, Exception):
			raise exc(msg)
		raise ValidationError(msg)

	def log_error(self, message, *args, **kwargs):
		self.log_calls.append(message)

	def whitelist(self, allow_guest=False, xss_safe=False, methods=None):
		def decorator(fn):
			fn.allow_guest = allow_guest
			return fn

		return decorator

	def install(self):
		sys.modules["frappe"] = self.module
		return self


_stub = FrappeStub().install()

from phpayroll.ph_payroll.page.my_timelog import my_timelog
from phpayroll.ph_payroll.page.my_timelog.my_timelog import (
	get_calendar_data,
	get_employee_timelog_summary,
	get_missing_entries,
)


ORDINARY_USER = "employee@example.com"
# 1st through 15th: one semi-monthly pay period, inside a calendar month.
PAY_PERIOD = ("2026-01-01", "2026-01-15")
# 32 inclusive days: longer than any calendar month.
OVER_ONE_MONTH = ("2026-01-01", "2026-02-01")
# Decades on both sides of the attack path.
DECADES = ("1970-01-01", "2070-01-01")
INVERTED = ("2026-06-01", "2026-01-01")


def inclusive_days(start, end):
	start_dt = real_datetime.strptime(start, "%Y-%m-%d")
	end_dt = real_datetime.strptime(end, "%Y-%m-%d")
	return (end_dt - start_dt).days + 1


class TestUnboundedTimelogDateRange(unittest.TestCase):
	def setUp(self):
		_stub.db.calls = []
		_stub.log_calls = []
		_stub.session.user = ORDINARY_USER

	def assert_rejected(self, fn, *args, **kwargs):
		_stub.db.calls = []
		_stub.log_calls = []
		try:
			result = fn(*args, **kwargs)
		except ValidationError as exc:
			self.assertTrue(str(exc).strip(), "rejection must carry an error message")
			self.assertEqual(
				_stub.db.calls,
				[],
				"database work ran before the date range was refused",
			)
			self.assertEqual(
				_stub.log_calls,
				[],
				"an error log was written before the date range was refused",
			)
			return
		self.fail(
			"{0} returned {1} after {2} database calls instead of rejecting the range".format(
				fn.__name__,
				type(result).__name__,
				len(_stub.db.calls),
			)
		)

	def test_pay_period_missing_entries_queries_each_day_for_ordinary_user(self):
		start, end = PAY_PERIOD
		result = get_missing_entries(start, end)
		days = inclusive_days(start, end)
		self.assertEqual(days, 15)
		self.assertEqual(len(result), days)
		self.assertEqual(len(_stub.db.calls), days * 2)
		for kind, doctype, filters, fieldname, _as_dict in _stub.db.calls:
			self.assertEqual(kind, "get_value")
			self.assertIn(doctype, ("Time In", "Time Out"))
			self.assertEqual(filters["employee"], ORDINARY_USER)
		self.assertEqual(_stub.log_calls, [])

	def test_pay_period_calendar_queries_each_day_for_ordinary_user(self):
		start, end = PAY_PERIOD
		result = get_calendar_data(start, end)
		days = inclusive_days(start, end)
		self.assertEqual(len(result), days)
		self.assertEqual(len(_stub.db.calls), days * 2)
		self.assertTrue(all(call[2]["employee"] == ORDINARY_USER for call in _stub.db.calls))
		self.assertEqual(_stub.log_calls, [])

	def test_pay_period_summary_for_ordinary_user(self):
		start, end = PAY_PERIOD
		result = get_employee_timelog_summary(
			employee=ORDINARY_USER, start_date=start, end_date=end
		)
		days = inclusive_days(start, end)
		self.assertEqual(result["missing_entries_count"], days)
		counts = [call for call in _stub.db.calls if call[0] == "count"]
		lookups = [call for call in _stub.db.calls if call[0] == "get_value"]
		self.assertEqual(len(counts), 2)
		self.assertEqual(len(lookups), days * 4)
		self.assertTrue(all(call[2]["employee"] == ORDINARY_USER for call in _stub.db.calls))
		self.assertEqual(_stub.log_calls, [])

	def test_over_one_month_missing_entries_rejected_before_queries(self):
		self.assertGreater(inclusive_days(*OVER_ONE_MONTH), 31)
		self.assert_rejected(get_missing_entries, *OVER_ONE_MONTH)

	def test_over_one_month_calendar_rejected_before_queries(self):
		self.assert_rejected(get_calendar_data, *OVER_ONE_MONTH)

	def test_over_one_month_summary_rejected_before_queries(self):
		self.assert_rejected(
			get_employee_timelog_summary,
			employee=ORDINARY_USER,
			start_date=OVER_ONE_MONTH[0],
			end_date=OVER_ONE_MONTH[1],
		)

	def test_decades_missing_entries_rejected_before_queries(self):
		self.assert_rejected(get_missing_entries, *DECADES)

	def test_decades_calendar_rejected_before_queries(self):
		self.assert_rejected(get_calendar_data, *DECADES)

	def test_decades_summary_rejected_before_queries(self):
		self.assert_rejected(
			get_employee_timelog_summary,
			start_date=DECADES[0],
			end_date=DECADES[1],
		)

	def test_inverted_missing_entries_rejected_before_queries(self):
		self.assert_rejected(get_missing_entries, *INVERTED)

	def test_inverted_calendar_rejected_before_queries(self):
		self.assert_rejected(get_calendar_data, *INVERTED)

	def test_inverted_summary_rejected_before_queries(self):
		self.assert_rejected(
			get_employee_timelog_summary,
			start_date=INVERTED[0],
			end_date=INVERTED[1],
		)

	def test_summary_defaults_to_the_current_month(self):
		fixed_now = real_datetime(2026, 3, 10, 15, 0, 0)

		class FrozenDatetime(real_datetime):
			@classmethod
			def now(cls, tz=None):
				return fixed_now

		original = my_timelog.datetime
		my_timelog.datetime = FrozenDatetime
		try:
			result = get_employee_timelog_summary()
		finally:
			my_timelog.datetime = original

		# 1 March through 10 March is inside one pay period.
		self.assertEqual(result["missing_entries_count"], 10)
		self.assertEqual(len(_stub.db.calls), 2 + 10 * 4)
		self.assertEqual(_stub.log_calls, [])

	def test_summary_open_start_is_rejected_before_queries(self):
		fixed_now = real_datetime(2026, 3, 10, 15, 0, 0)

		class FrozenDatetime(real_datetime):
			@classmethod
			def now(cls, tz=None):
				return fixed_now

		original = my_timelog.datetime
		my_timelog.datetime = FrozenDatetime
		try:
			self.assert_rejected(
				get_employee_timelog_summary,
				start_date="1970-01-01",
				end_date=None,
			)
		finally:
			my_timelog.datetime = original


if __name__ == "__main__":
	unittest.main()
