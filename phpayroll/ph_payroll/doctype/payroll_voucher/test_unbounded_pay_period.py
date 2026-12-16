# -*- coding: utf-8 -*-
# Copyright (c) 2026, Agilasoft Technologies Inc. and Contributors
# See license.txt
"""Pay periods longer than one cycle must be rejected before they do work.

A signed-in caller who is not a payroll role can pass date_from and date_to to
preview_payroll, run_payroll, and (via a stored voucher) recompute_payroll_voucher.
The inclusive span must be at most 31 days. A longer span must raise
ValidationError before employees are loaded, before any calendar day is
allocated or queried, and before a voucher is saved.

These tests fail while that cap is missing.

Not covered here, because they do not share this per-day voucher walk:
run_13th_month (one aggregate query, no day list), prepare_salary_slips and
earnings.dates_between (blocked on the default legacy engine by
assert_hrms_payroll), and my_timelog / attendance exception reports (a single
user's own rows, or a report, not a payroll run).
"""

from __future__ import unicode_literals

import datetime
import inspect
import sys
import types
import unittest


MAX_INCLUSIVE_DAYS = 31
BRANCH = "Main"
EMPLOYEE = "EMP-0001"


class ValidationError(Exception):
	pass


class PermissionError(Exception):
	pass


class DoesNotExistError(ValidationError):
	pass


class _Flags:
	def get(self, key, default=None):
		return getattr(self, key, default)


class _Session:
	def __init__(self):
		self.user = "employee@example.com"


class _Row:
	def __init__(self, values=None):
		if values:
			self.__dict__.update(values)

	def get(self, key, default=None):
		return self.__dict__.get(key, default)


class _Doc:
	def __init__(self, doctype):
		self.doctype = doctype
		self.name = None
		self.items = []
		self.deductions = []

	def append(self, field, values=None):
		row = _Row(values or {})
		getattr(self, field).append(row)
		return row

	def set(self, field, value):
		setattr(self, field, value)
		return value

	def get(self, field, default=None):
		return getattr(self, field, default)

	def save(self, ignore_permissions=False):
		if not self.name:
			self.name = "PV-{0}".format(len(STATE["saves"]) + 1)
		STATE["saves"].append(
			{
				"doctype": self.doctype,
				"name": self.name,
				"date_from": self.date_from,
				"date_to": self.date_to,
				"ignore_permissions": ignore_permissions,
			}
		)
		return self


class _DB:
	def get_value(self, doctype, name, fieldname=None, as_dict=False, **kwargs):
		STATE["get_value"].append((doctype, name, fieldname))
		if doctype == "Employee" and isinstance(name, dict):
			return EMPLOYEE
		if doctype == "Employee" and isinstance(fieldname, (list, tuple)):
			return _Row(
				{"basic_hours": 8, "hourly_rate": 100, "allow_incentive": 0}
			)
		return None

	def exists(self, doctype, name=None):
		return False

	def sql(self, *args, **kwargs):
		STATE["sql"] += 1
		return []

	def get_list(self, *args, **kwargs):
		return []

	def count(self, *args, **kwargs):
		return 0


def _employee_doc():
	doc = _Doc("Employee")
	doc.name = EMPLOYEE
	doc.employee_name = "Payroll Subject"
	doc.basic_hours = 8
	doc.hourly_rate = 100
	doc.allow_incentive = 0
	doc.hdmf_contribution = 0
	doc.sss_contribution = 0
	doc.phic_contribution = 0
	doc.company = None
	doc.reporting_branch = BRANCH
	return doc


class _Settings:
	income_tax_enabled = 0
	enable_13th_month = 0
	include_special_in_13th_month_base = 0
	withholding_method = None

	def get(self, name):
		return []


def _reset_state():
	STATE["saves"].clear()
	STATE["get_all"].clear()
	STATE["get_value"].clear()
	STATE["sql"] = 0
	STATE["dates_allocated"] = 0
	STATE["day_fetches"] = 0
	STATE["add_days"] = 0
	STATE["roles"] = ["All", "Employee"]
	STATE["vouchers"].clear()
	frappe.session.user = "employee@example.com"
	frappe.flags.ignore_payroll_period_lock = False


STATE = {
	"saves": [],
	"get_all": [],
	"get_value": [],
	"sql": 0,
	"dates_allocated": 0,
	"day_fetches": 0,
	"add_days": 0,
	"roles": ["All", "Employee"],
	"vouchers": {},
}


def _throw(msg, exc=ValidationError, title=None, **kwargs):
	if isinstance(exc, type) and issubclass(exc, BaseException):
		raise exc(msg)
	raise exc


def _whitelist(allow_guest=False, xss_safe=False, methods=None):
	"""Match frappe.whitelist: register the function, do not check a role."""

	def inner(fn):
		WHITELIST[fn] = bool(allow_guest)
		return fn

	return inner


def _getdate(string_date=None, parse_day_first=False):
	# frappe.utils.data.getdate for the ISO dates this API receives.
	if not string_date:
		return datetime.date.today()
	if isinstance(string_date, datetime.datetime):
		return string_date.date()
	if isinstance(string_date, datetime.date):
		return string_date
	if not isinstance(string_date, str) or string_date.startswith(("0001-01-01", "0000-00-00")):
		return None
	try:
		return datetime.date.fromisoformat(string_date[:10])
	except ValueError:
		_throw("{0} is not a valid date string.".format(string_date))


def _get_datetime(datetime_str=None):
	if datetime_str is None:
		return datetime.datetime.now()
	if isinstance(datetime_str, datetime.datetime):
		return datetime_str
	if isinstance(datetime_str, datetime.date):
		return datetime.datetime.combine(datetime_str, datetime.time())
	if isinstance(datetime_str, str):
		try:
			return datetime.datetime.fromisoformat(datetime_str)
		except ValueError:
			return None
	return None


def _add_days(date, days):
	# frappe.utils.data.add_days -> add_to_date(..., days=days) for a date.
	STATE["add_days"] += 1
	parsed = _getdate(date)
	return parsed + datetime.timedelta(days=int(days))


def _flt(value, precision=None):
	if value is None:
		return 0.0
	if isinstance(value, str):
		value = value.replace(",", "")
	try:
		return float(value)
	except (TypeError, ValueError):
		return 0.0


def _cint(value, default=0):
	if value is None:
		return default
	try:
		return int(value)
	except (TypeError, ValueError):
		try:
			return int(float(value))
		except (TypeError, ValueError):
			return default


def _get_first_day(dt, d_years=0, d_months=0, as_str=False):
	parsed = _getdate(dt)
	month_index = parsed.month - 1 + d_months
	year = parsed.year + d_years + month_index // 12
	month = month_index % 12 + 1
	first = datetime.date(year, month, 1)
	if as_str:
		return first.isoformat()
	return first


def _get_last_day(dt):
	return _get_first_day(dt, 0, 1) - datetime.timedelta(days=1)


def _get_all(doctype, *args, **kwargs):
	# frappe.get_all forces ignore_permissions and does not apply the caller's roles.
	kwargs["ignore_permissions"] = True
	STATE["get_all"].append((doctype, kwargs.get("filters"), kwargs["ignore_permissions"]))
	if doctype == "Employee":
		return [_Row({"name": EMPLOYEE})]
	return []


def _get_doc(doctype, name=None, *args, **kwargs):
	if doctype == "Payroll Voucher":
		return STATE["vouchers"][name]
	if doctype == "Employee":
		return _employee_doc()
	raise DoesNotExistError(doctype)


def _new_doc(doctype):
	return _Doc(doctype)


def _get_cached_doc(doctype, name):
	return _employee_doc()


def _get_single(doctype):
	return _Settings()


def _get_roles(user=None):
	return list(STATE["roles"])


def _install_frappe_stub():
	frappe_mod = types.ModuleType("frappe")
	utils_mod = types.ModuleType("frappe.utils")
	model_mod = types.ModuleType("frappe.model")
	document_mod = types.ModuleType("frappe.model.document")

	document_mod.Document = _Doc
	utils_mod.cint = _cint
	utils_mod.flt = _flt
	utils_mod.getdate = _getdate
	utils_mod.add_days = _add_days
	utils_mod.get_datetime = _get_datetime
	utils_mod.time_diff_in_hours = lambda end, start: 0.0
	utils_mod.get_first_day = _get_first_day
	utils_mod.get_last_day = _get_last_day
	utils_mod.fmt_money = lambda value, *args, **kwargs: str(value)

	frappe_mod.utils = utils_mod
	frappe_mod.model = model_mod
	frappe_mod.whitelist = _whitelist
	frappe_mod.throw = _throw
	frappe_mod.msgprint = lambda *args, **kwargs: None
	frappe_mod._ = lambda message, *args, **kwargs: message
	frappe_mod.bold = lambda text: str(text)
	frappe_mod.get_all = _get_all
	frappe_mod.get_doc = _get_doc
	frappe_mod.new_doc = _new_doc
	frappe_mod.get_cached_doc = _get_cached_doc
	frappe_mod.get_single = _get_single
	frappe_mod.get_roles = _get_roles
	frappe_mod.ValidationError = ValidationError
	frappe_mod.PermissionError = PermissionError
	frappe_mod.DoesNotExistError = DoesNotExistError
	frappe_mod.flags = _Flags()
	frappe_mod.session = _Session()
	frappe_mod.db = _DB()
	frappe_mod.defaults = types.SimpleNamespace(get_user_default=lambda key: None)
	frappe_mod._dict = lambda value=None: _Row(value or {})

	sys.modules["frappe"] = frappe_mod
	sys.modules["frappe.utils"] = utils_mod
	sys.modules["frappe.model"] = model_mod
	sys.modules["frappe.model.document"] = document_mod
	return frappe_mod


WHITELIST_SENTINEL = object()
WHITELIST = {}
frappe = _install_frappe_stub()

from phpayroll.ph_payroll.doctype.payroll_voucher import payroll_voucher as voucher_mod  # noqa: E402


_REAL_GET_DATES = voucher_mod.get_dates_between
_REAL_FETCH_DAY = voucher_mod.fetch_time_and_sales


def _counting_get_dates(start_date, end_date):
	dates = _REAL_GET_DATES(start_date, end_date)
	STATE["dates_allocated"] += len(dates)
	return dates


def _counting_fetch_day(*args, **kwargs):
	STATE["day_fetches"] += 1
	return _REAL_FETCH_DAY(*args, **kwargs)


voucher_mod.get_dates_between = _counting_get_dates
voucher_mod.fetch_time_and_sales = _counting_fetch_day


def _get_newargs(fn, kwargs):
	"""frappe.get_newargs: drop keys the method does not accept, plus ignore_permissions and flags."""
	parameters = inspect.signature(fn).parameters
	variable_kwargs = any(
		parameter.kind == inspect.Parameter.VAR_KEYWORD for parameter in parameters.values()
	)
	if variable_kwargs:
		newargs = dict(kwargs)
	else:
		newargs = {key: value for key, value in kwargs.items() if key in parameters}
	newargs.pop("ignore_permissions", None)
	newargs.pop("flags", None)
	return newargs


def _is_whitelisted(method):
	"""frappe.is_whitelisted: Guest is refused unless allow_guest; no role check."""
	is_guest = frappe.session.user == "Guest"
	allow_guest = WHITELIST.get(method, WHITELIST_SENTINEL)
	if allow_guest is WHITELIST_SENTINEL or (is_guest and not allow_guest):
		_throw(
			"You are not permitted to access this resource. Login to access",
			PermissionError,
		)


def dispatch_whitelisted(cmd, form):
	"""frappe.handler.execute_cmd for a dotted whitelisted method."""
	method = {
		"phpayroll.ph_payroll.doctype.payroll_voucher.payroll_voucher.preview_payroll": voucher_mod.preview_payroll,
		"phpayroll.ph_payroll.doctype.payroll_voucher.payroll_voucher.run_payroll": voucher_mod.run_payroll,
		"phpayroll.ph_payroll.doctype.payroll_voucher.payroll_voucher.recompute_payroll_voucher": voucher_mod.recompute_payroll_voucher,
	}[cmd]
	_is_whitelisted(method)
	return method(**_get_newargs(method, form))


def _inclusive_days(date_from, date_to):
	return (_getdate(date_to) - _getdate(date_from)).days + 1


def _work_summary():
	employee_loads = [row for row in STATE["get_all"] if row[0] == "Employee"]
	return (
		"employees={0} dates={1} day_fetches={2} add_days={3} sql={4} saves={5}"
	).format(
		len(employee_loads),
		STATE["dates_allocated"],
		STATE["day_fetches"],
		STATE["add_days"],
		STATE["sql"],
		len(STATE["saves"]),
	)


def _work_happened():
	employee_loads = [row for row in STATE["get_all"] if row[0] == "Employee"]
	return bool(
		employee_loads
		or STATE["dates_allocated"]
		or STATE["day_fetches"]
		or STATE["add_days"]
		or STATE["sql"]
		or STATE["saves"]
	)


class UnboundedPayPeriodTest(unittest.TestCase):
	def setUp(self):
		_reset_state()

	def _assert_span_rejected(self, call):
		try:
			call()
		except ValidationError:
			self.assertFalse(
				_work_happened(),
				"span was refused only after employees, dates, queries, or voucher saves: {0}".format(
					_work_summary()
				),
			)
			return
		self.fail("span was accepted ({0})".format(_work_summary()))

	def test_guest_is_rejected_before_preview_or_run(self):
		frappe.session.user = "Guest"
		form = {"date_from": "2024-01-01", "date_to": "2024-01-15", "branch": BRANCH, "cmd": "x"}
		for cmd in (
			"phpayroll.ph_payroll.doctype.payroll_voucher.payroll_voucher.preview_payroll",
			"phpayroll.ph_payroll.doctype.payroll_voucher.payroll_voucher.run_payroll",
		):
			with self.assertRaises(PermissionError):
				dispatch_whitelisted(cmd, form)
		self.assertFalse(_work_happened())

	def test_employee_preview_rejects_thirty_two_day_span(self):
		self.assertEqual(WHITELIST[voucher_mod.preview_payroll], False)
		self.assertIn("Employee", frappe.get_roles())
		self.assertNotIn("Payroll Manager", frappe.get_roles())
		date_from, date_to = "2024-01-01", "2024-02-01"
		self.assertGreater(_inclusive_days(date_from, date_to), MAX_INCLUSIVE_DAYS)

		def call():
			dispatch_whitelisted(
				"phpayroll.ph_payroll.doctype.payroll_voucher.payroll_voucher.preview_payroll",
				{
					"cmd": "phpayroll.ph_payroll.doctype.payroll_voucher.payroll_voucher.preview_payroll",
					"date_from": date_from,
					"date_to": date_to,
					"branch": BRANCH,
					"ignore_permissions": True,
					"flags": {"ignore_permissions": True},
				},
			)

		self._assert_span_rejected(call)

	def test_employee_run_rejects_thirty_two_day_span_before_save(self):
		date_from, date_to = "2024-01-01", "2024-02-01"

		def call():
			dispatch_whitelisted(
				"phpayroll.ph_payroll.doctype.payroll_voucher.payroll_voucher.run_payroll",
				{"date_from": date_from, "date_to": date_to, "branch": BRANCH},
			)

		self._assert_span_rejected(call)
		self.assertEqual(STATE["saves"], [])

	def test_employee_dry_run_string_rejects_thirty_two_day_span(self):
		date_from, date_to = "2024-03-01", "2024-04-01"

		def call():
			dispatch_whitelisted(
				"phpayroll.ph_payroll.doctype.payroll_voucher.payroll_voucher.run_payroll",
				{
					"date_from": date_from,
					"date_to": date_to,
					"branch": BRANCH,
					"dry_run": "1",
				},
			)

		self._assert_span_rejected(call)

	def test_payroll_manager_preview_rejects_multi_decade_span(self):
		frappe.session.user = "payroll.manager@example.com"
		STATE["roles"] = ["All", "Payroll Manager"]
		date_from, date_to = "2000-01-01", "2030-01-01"
		self.assertGreater(_inclusive_days(date_from, date_to), 365 * 20)

		def call():
			dispatch_whitelisted(
				"phpayroll.ph_payroll.doctype.payroll_voucher.payroll_voucher.preview_payroll",
				{"date_from": date_from, "date_to": date_to, "branch": BRANCH},
			)

		self._assert_span_rejected(call)

	def test_payroll_manager_run_rejects_multi_decade_span_before_save(self):
		frappe.session.user = "payroll.manager@example.com"
		STATE["roles"] = ["All", "Payroll Manager"]
		date_from, date_to = "2000-01-01", "2030-01-01"

		def call():
			dispatch_whitelisted(
				"phpayroll.ph_payroll.doctype.payroll_voucher.payroll_voucher.run_payroll",
				{"date_from": date_from, "date_to": date_to, "branch": BRANCH, "dry_run": "0"},
			)

		self._assert_span_rejected(call)

	def test_recompute_rejects_stored_span_over_31_days_before_walk_and_save(self):
		voucher = _Doc("Payroll Voucher")
		voucher.name = "PV-LONG"
		voucher.employee = EMPLOYEE
		voucher.branch = BRANCH
		voucher.run_type = voucher_mod.RUN_TYPE_REGULAR
		voucher.date_from = "2020-01-01"
		voucher.date_to = "2024-01-01"
		STATE["vouchers"]["PV-LONG"] = voucher
		self.assertGreater(_inclusive_days(voucher.date_from, voucher.date_to), MAX_INCLUSIVE_DAYS)

		def call():
			dispatch_whitelisted(
				"phpayroll.ph_payroll.doctype.payroll_voucher.payroll_voucher.recompute_payroll_voucher",
				{"voucher_name": "PV-LONG"},
			)

		try:
			call()
		except ValidationError:
			self.assertEqual(STATE["dates_allocated"], 0)
			self.assertEqual(STATE["day_fetches"], 0)
			self.assertEqual(STATE["add_days"], 0)
			self.assertEqual(STATE["sql"], 0)
			self.assertEqual(STATE["saves"], [])
			return
		self.fail("recompute accepted a long stored span ({0})".format(_work_summary()))

	def test_thirty_one_day_period_still_runs(self):
		date_from, date_to = "2024-01-01", "2024-01-31"
		self.assertEqual(_inclusive_days(date_from, date_to), MAX_INCLUSIVE_DAYS)

		preview = dispatch_whitelisted(
			"phpayroll.ph_payroll.doctype.payroll_voucher.payroll_voucher.preview_payroll",
			{"date_from": date_from, "date_to": date_to, "branch": BRANCH},
		)
		self.assertEqual(len(preview), 1)
		self.assertEqual(preview[0]["employee"], EMPLOYEE)
		employee_loads = [row for row in STATE["get_all"] if row[0] == "Employee"]
		self.assertTrue(employee_loads)
		self.assertEqual(employee_loads[0][1]["reporting_branch"], BRANCH)
		self.assertEqual(employee_loads[0][2], True)
		self.assertEqual(STATE["dates_allocated"], MAX_INCLUSIVE_DAYS)
		self.assertEqual(STATE["day_fetches"], MAX_INCLUSIVE_DAYS)
		self.assertEqual(STATE["saves"], [])

		_reset_state()
		dispatch_whitelisted(
			"phpayroll.ph_payroll.doctype.payroll_voucher.payroll_voucher.run_payroll",
			{"date_from": date_from, "date_to": date_to, "branch": BRANCH, "dry_run": 0},
		)
		self.assertGreaterEqual(len(STATE["saves"]), 1)
		self.assertEqual(str(STATE["saves"][0]["date_from"]), date_from)
		self.assertEqual(str(STATE["saves"][0]["date_to"]), date_to)
		self.assertEqual(STATE["dates_allocated"], MAX_INCLUSIVE_DAYS)
		self.assertEqual(STATE["day_fetches"], MAX_INCLUSIVE_DAYS)


if __name__ == "__main__":
	unittest.main()
