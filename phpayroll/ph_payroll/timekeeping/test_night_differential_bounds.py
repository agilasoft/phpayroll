# -*- coding: utf-8 -*-
"""Night differential must not walk every minute of an unbounded clock span.

These tests fail while a payroll preview can spend request time proportional
to the minutes between Time In and Time Out. Run:

    python3 -m unittest phpayroll.ph_payroll.timekeeping.test_night_differential_bounds
"""

from __future__ import unicode_literals

import signal
import sys
import types
import unittest
from datetime import date, datetime, timedelta
from unittest.mock import patch


# One duty span. An overnight shift fits; years of minute-stepping do not.
_MAX_NIGHT_HOURS = 24.0
_WALK_BUDGET_SECONDS = 1.0
_FAR_IN = "2015-01-01 20:00:00"
_FAR_OUT = "2095-01-01 20:00:00"


class _MinuteWalkBudgetExceeded(BaseException):
	"""Not an Exception, so payroll's broad except cannot swallow the budget."""


def _install_frappe_shim_if_needed():
	"""Provide the frappe helpers this app imports when the bench is absent.

	Conversions follow Frappe 16.65.0 (frappe/utils/data.py getdate, get_datetime,
	cint, flt; frappe/exceptions.py ValidationError; frappe/utils/messages.py throw).
	"""
	try:
		import frappe  # noqa: F401
		from frappe.utils import cint, get_datetime  # noqa: F401

		return
	except ImportError:
		pass

	def is_invalid_date_string(date_string):
		return not isinstance(date_string, str) or (
			(not date_string) or (date_string or "").startswith(("0001-01-01", "0000-00-00"))
		)

	def get_datetime(datetime_str=None):
		if datetime_str is None:
			return datetime.now()
		if isinstance(datetime_str, (datetime, timedelta)):
			return datetime_str
		if isinstance(datetime_str, (list, tuple)):
			return datetime(*datetime_str)
		if isinstance(datetime_str, date):
			return datetime.combine(datetime_str, datetime.min.time())
		if is_invalid_date_string(datetime_str):
			return None
		try:
			return datetime.fromisoformat(datetime_str)
		except ValueError:
			from dateutil import parser

			return parser.parse(datetime_str)

	def getdate(string_date=None, parse_day_first=False):
		if not string_date:
			return get_datetime().date()
		if isinstance(string_date, datetime):
			return string_date.date()
		if isinstance(string_date, date):
			return string_date
		if is_invalid_date_string(string_date):
			return None
		try:
			return date.fromisoformat(string_date)
		except ValueError:
			from dateutil import parser

			return parser.parse(string_date, dayfirst=parse_day_first).date()

	def cint(s, default=0):
		if s is None:
			return default
		try:
			return int(s)
		except Exception:
			try:
				return int(float(s))
			except Exception:
				return default

	def flt(s, precision=None, rounding_method=None):
		if s is None:
			return 0.0
		if isinstance(s, str):
			s = s.replace(",", "")
		try:
			num = float(s)
			if precision is not None:
				num = round(num, precision)
		except Exception:
			num = 0.0
		return num

	def add_days(value, days):
		return getdate(value) + timedelta(days=days)

	def time_diff_in_hours(later, earlier):
		return (get_datetime(later) - get_datetime(earlier)).total_seconds() / 3600.0

	class ValidationError(Exception):
		http_status_code = 417

	class PermissionError(Exception):
		http_status_code = 403

	def throw(msg, exc=ValidationError, title=None, **kwargs):
		if isinstance(exc, type) and issubclass(exc, BaseException):
			raise exc(msg)
		if isinstance(exc, BaseException):
			raise exc
		raise ValidationError(msg)

	def whitelist(*args, **kwargs):
		def decorator(fn):
			return fn

		if len(args) == 1 and callable(args[0]) and not kwargs:
			return args[0]
		return decorator

	def _(msg, *args, **kwargs):
		return msg

	class Document(object):
		def __init__(self, *args, **kwargs):
			self.flags = types.SimpleNamespace()

		def validate(self):
			return None

		def get(self, key, default=None):
			return getattr(self, key, default)

	class _DB(object):
		def exists(self, *args, **kwargs):
			return False

		def sql(self, *args, **kwargs):
			return []

		def get_list(self, *args, **kwargs):
			return []

		def get_value(self, *args, **kwargs):
			return None

	frappe_mod = types.ModuleType("frappe")
	utils_mod = types.ModuleType("frappe.utils")
	document_mod = types.ModuleType("frappe.model.document")
	model_mod = types.ModuleType("frappe.model")
	exceptions_mod = types.ModuleType("frappe.exceptions")

	utils_mod.cint = cint
	utils_mod.flt = flt
	utils_mod.getdate = getdate
	utils_mod.get_datetime = get_datetime
	utils_mod.add_days = add_days
	utils_mod.time_diff_in_hours = time_diff_in_hours
	document_mod.Document = Document
	exceptions_mod.ValidationError = ValidationError
	exceptions_mod.PermissionError = PermissionError

	frappe_mod._ = _
	frappe_mod.whitelist = whitelist
	frappe_mod.throw = throw
	frappe_mod.msgprint = lambda *args, **kwargs: None
	frappe_mod.ValidationError = ValidationError
	frappe_mod.PermissionError = PermissionError
	frappe_mod.db = _DB()
	frappe_mod.flags = types.SimpleNamespace()
	frappe_mod.get_all = lambda *args, **kwargs: []
	frappe_mod.get_roles = lambda *args, **kwargs: ["Payroll Staff"]
	frappe_mod.utils = utils_mod
	frappe_mod.exceptions = exceptions_mod

	sys.modules["frappe"] = frappe_mod
	sys.modules["frappe.utils"] = utils_mod
	sys.modules["frappe.model"] = model_mod
	sys.modules["frappe.model.document"] = document_mod
	sys.modules["frappe.exceptions"] = exceptions_mod


_install_frappe_shim_if_needed()

import frappe  # noqa: E402

from phpayroll.ph_payroll.timekeeping.policy import count_night_hours  # noqa: E402


def _night_settings(enabled):
	return {
		"enable_night_differential": 1 if enabled else 0,
		"night_window_start": "22:00:00",
		"night_window_end": "06:00:00",
		"night_differential_multiplier": 0.1,
		"default_ot_multiplier": 1.25,
		"apply_rest_day_sunday": 0,
		"rest_day_rate": 0,
		"time_rounding_minutes": 0,
		"time_minimum_paid_hours": 0,
		"unpaid_break_minutes_per_day": 0,
		"unpaid_break_apply_after_hours": 0,
	}


class _Voucher(object):
	def __init__(self):
		self.basic_hours = 8
		self.hourly_rate = 100
		self.items = []
		self.deductions = []

	def append(self, field, row=None):
		stored = dict(row or {})
		getattr(self, field).append(stored)
		return stored


def _call_within_budget(fn):
	def _handler(signum, frame):
		raise _MinuteWalkBudgetExceeded()

	previous = signal.signal(signal.SIGALRM, _handler)
	signal.setitimer(signal.ITIMER_REAL, _WALK_BUDGET_SECONDS)
	try:
		return fn()
	finally:
		signal.setitimer(signal.ITIMER_REAL, 0.0)
		signal.signal(signal.SIGALRM, previous)


class TestNightDifferentialBounds(unittest.TestCase):
	def test_overnight_shift_counts_night_window(self):
		hours = count_night_hours(
			datetime(2020, 1, 1, 22, 0, 0),
			datetime(2020, 1, 2, 6, 0, 0),
			22,
			0,
			6,
			0,
		)
		self.assertAlmostEqual(hours, 8.0, places=4)

	def test_same_day_evening_counts_only_night_minutes(self):
		hours = count_night_hours(
			datetime(2020, 1, 1, 21, 0, 0),
			datetime(2020, 1, 1, 23, 0, 0),
			22,
			0,
			6,
			0,
		)
		self.assertAlmostEqual(hours, 1.0, places=4)

	def test_empty_or_reversed_span_is_zero(self):
		start = datetime(2020, 1, 1, 22, 0, 0)
		self.assertEqual(count_night_hours(None, start, 22, 0, 6, 0), 0.0)
		self.assertEqual(count_night_hours(start, start, 22, 0, 6, 0), 0.0)
		self.assertEqual(
			count_night_hours(start, start - timedelta(hours=1), 22, 0, 6, 0),
			0.0,
		)

	def test_multi_year_clock_span_is_bounded(self):
		"""80 years of minutes must not be walked, and must not be paid in full."""

		def _count():
			return count_night_hours(
				datetime(2015, 1, 1, 20, 0, 0),
				datetime(2095, 1, 1, 20, 0, 0),
				22,
				0,
				6,
				0,
			)

		try:
			hours = _call_within_budget(_count)
		except _MinuteWalkBudgetExceeded:
			self.fail(
				"count_night_hours walked minute-by-minute past a one-second budget"
			)
		self.assertLessEqual(hours, _MAX_NIGHT_HOURS)
		self.assertGreaterEqual(hours, 2.0)

	def test_payroll_day_bounds_far_clock_out_when_night_differential_is_on(self):
		from phpayroll.ph_payroll.doctype.payroll_voucher.payroll_voucher import (
			fetch_cash_count_and_populate_items,
		)

		voucher = _Voucher()

		def _populate():
			fetch_cash_count_and_populate_items(
				"EMP-0001",
				"2015-01-01",
				"Main",
				8,
				_FAR_IN,
				_FAR_OUT,
				voucher,
			)

		with patch(
			"phpayroll.ph_payroll.doctype.payroll_settings.payroll_settings.get_timekeeping_settings",
			return_value=_night_settings(True),
		):
			try:
				_call_within_budget(_populate)
			except _MinuteWalkBudgetExceeded:
				self.fail(
					"payroll day calculation walked minute-by-minute past a one-second budget"
				)

		self.assertTrue(voucher.items, "night differential did not finish the payroll day")
		pay = voucher.items[-1]["night_diff_pay"]
		# 24 night hours * hourly rate 100 * multiplier 0.1
		self.assertLessEqual(pay, _MAX_NIGHT_HOURS * 100 * 0.1)
		self.assertGreaterEqual(pay, 2.0 * 100 * 0.1)

	def test_payroll_day_skips_night_walk_when_setting_is_off(self):
		from phpayroll.ph_payroll.doctype.payroll_voucher.payroll_voucher import (
			fetch_cash_count_and_populate_items,
		)

		voucher = _Voucher()

		def _populate():
			fetch_cash_count_and_populate_items(
				"EMP-0001",
				"2015-01-01",
				"Main",
				8,
				_FAR_IN,
				_FAR_OUT,
				voucher,
			)

		with patch(
			"phpayroll.ph_payroll.doctype.payroll_settings.payroll_settings.get_timekeeping_settings",
			return_value=_night_settings(False),
		):
			try:
				_call_within_budget(_populate)
			except _MinuteWalkBudgetExceeded:
				self.fail("night differential ran while the setting was off")

		self.assertTrue(voucher.items)
		self.assertEqual(voucher.items[-1]["night_diff_pay"], 0.0)

	def test_payroll_day_pays_ordinary_overnight_shift(self):
		from phpayroll.ph_payroll.doctype.payroll_voucher.payroll_voucher import (
			fetch_cash_count_and_populate_items,
		)

		voucher = _Voucher()
		with patch(
			"phpayroll.ph_payroll.doctype.payroll_settings.payroll_settings.get_timekeeping_settings",
			return_value=_night_settings(True),
		):
			fetch_cash_count_and_populate_items(
				"EMP-0001",
				"2020-01-01",
				"Main",
				8,
				"2020-01-01 22:00:00",
				"2020-01-02 06:00:00",
				voucher,
			)

		self.assertEqual(len(voucher.items), 1)
		self.assertAlmostEqual(voucher.items[0]["night_diff_pay"], 80.0, places=4)


def _controller_doc(cls, **fields):
	doc = cls.__new__(cls)
	doc.flags = types.SimpleNamespace()
	for key, value in fields.items():
		setattr(doc, key, value)

	def _get(key, default=None):
		return getattr(doc, key, default)

	doc.get = _get
	return doc


class TestClockSpanRejection(unittest.TestCase):
	def test_time_out_rejects_clock_years_after_duty_date(self):
		from phpayroll.ph_payroll.doctype.time_out.time_out import TimeOut

		doc = _controller_doc(
			TimeOut,
			doctype="Time Out",
			date="2020-01-01",
			time="2030-01-01 08:00:00",
			employee="EMP-0001",
			branch="Main",
		)
		with self.assertRaises(frappe.ValidationError):
			doc.validate()

	def test_time_out_rejects_clock_several_days_after_duty_date(self):
		from phpayroll.ph_payroll.doctype.time_out.time_out import TimeOut

		doc = _controller_doc(
			TimeOut,
			doctype="Time Out",
			date="2020-01-01",
			time="2020-01-04 08:00:00",
			employee="EMP-0001",
			branch="Main",
		)
		with self.assertRaises(frappe.ValidationError):
			doc.validate()

	def test_time_out_allows_duty_date_and_next_morning(self):
		from phpayroll.ph_payroll.doctype.time_out.time_out import TimeOut

		for clock in ("2020-01-01 17:00:00", "2020-01-02 06:00:00"):
			doc = _controller_doc(
				TimeOut,
				doctype="Time Out",
				date="2020-01-01",
				time=clock,
				employee="EMP-0001",
				branch="Main",
			)
			doc.validate()

	def test_manual_attendance_rejects_clock_years_after_duty_date(self):
		from phpayroll.ph_payroll.doctype.manual_attendance.manual_attendance import (
			ManualAttendance,
		)

		doc = _controller_doc(
			ManualAttendance,
			doctype="Manual Attendance",
			date="2020-01-01",
			time="2030-01-01 08:00:00",
			employee="EMP-0001",
			branch="Main",
			type="Time Out",
		)
		with self.assertRaises(frappe.ValidationError):
			doc.validate()

	def test_manual_attendance_allows_next_morning(self):
		from phpayroll.ph_payroll.doctype.manual_attendance.manual_attendance import (
			ManualAttendance,
		)

		doc = _controller_doc(
			ManualAttendance,
			doctype="Manual Attendance",
			date="2020-01-01",
			time="2020-01-02 06:00:00",
			employee="EMP-0001",
			branch="Main",
			type="Time Out",
		)
		doc.validate()


if __name__ == "__main__":
	unittest.main()
