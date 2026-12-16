# Copyright (c) 2026, Agilasoft Technologies Inc. and contributors
# For license information, please see license.txt

"""Pay-period bounds for salary preparation and the legacy voucher day walk.

A single pay cycle is at most one calendar month, so 31 inclusive days is the
longest span these entry points may walk. A longer caller-supplied range must
raise frappe.ValidationError before any document is inserted, saved, or
submitted, and before the per-day loop runs.

These tests fail while that limit is missing.
"""

from __future__ import annotations

import datetime
import sys
import types
import unittest


# Longest inclusive span that is still one pay cycle (a 31-day month).
MAX_INCLUSIVE_PAY_PERIOD_DAYS = 31


class _Dict(dict):
	def __getattr__(self, key):
		try:
			return self[key]
		except KeyError as exc:
			raise AttributeError(key) from exc

	def __setattr__(self, key, value):
		self[key] = value


class Flags:
	def __init__(self):
		self.ignore_permissions = False
		self.ignore_validate = False
		self.ignore_payroll_period_lock = False
		self.in_migrate = False

	def get(self, key, default=None):
		return getattr(self, key, default)


class World:
	def __init__(self):
		self.reset()

	def reset(self):
		self.engine = "Frappe HR Salary Slip"
		self.day_steps = 0
		self.writes = []
		self.existing_slip = None
		self.user = "employee.user@example.com"


world = World()

EMPLOYEE = {
	"name": "EMP-0001",
	"employee_name": "Pat Employee",
	"company": "Acme",
	"status": "Active",
	"reporting_branch": "MAIN",
	"hourly_rate": 100,
	"basic_hours": 8,
	"allow_incentive": 0,
	"sss_contribution": 0,
	"phic_contribution": 0,
	"hdmf_contribution": 0,
	"is_mwe": 0,
}


def getdate(value=None, parse_day_first=False):
	# frappe/utils/data.py getdate at frappe v16.65.0, ISO dates only.
	del parse_day_first
	if not value:
		return datetime.date.today()
	if isinstance(value, datetime.datetime):
		return value.date()
	if isinstance(value, datetime.date):
		return value
	return datetime.date.fromisoformat(str(value)[:10])


def get_datetime(value=None):
	# frappe/utils/data.py get_datetime at frappe v16.65.0.
	if value is None:
		return datetime.datetime.now()
	if isinstance(value, datetime.datetime):
		return value
	if isinstance(value, datetime.date):
		return datetime.datetime.combine(value, datetime.time())
	return datetime.datetime.fromisoformat(str(value))


def add_days(date, days):
	# frappe/utils/data.py add_days -> add_to_date(days=) at frappe v16.65.0.
	world.day_steps += 1
	return getdate(date) + datetime.timedelta(days=int(days))


def get_first_day(dt, d_years=0, d_months=0, as_str=False):
	# frappe/utils/data.py get_first_day at frappe v16.65.0.
	dt = getdate(dt)
	overflow_years, month = divmod(dt.month + d_months - 1, 12)
	year = dt.year + d_years + overflow_years
	day = datetime.date(year, month + 1, 1)
	return day.strftime("%Y-%m-%d") if as_str else day


def get_last_day(dt):
	# frappe/utils/data.py get_last_day at frappe v16.65.0.
	return get_first_day(dt, 0, 1) + datetime.timedelta(days=-1)


def flt(value, precision=None):
	if value is None or value == "":
		return 0.0
	if isinstance(value, str):
		value = value.replace(",", "")
	try:
		number = float(value)
	except (TypeError, ValueError):
		return 0.0
	if precision is not None:
		return round(number, precision)
	return number


def cint(value, default=0):
	if value is None:
		return default
	try:
		return int(value)
	except (TypeError, ValueError):
		try:
			return int(float(value))
		except (TypeError, ValueError):
			return default


def time_diff_in_hours(end, start):
	return round((get_datetime(end) - get_datetime(start)).total_seconds() / 3600, 6)


def fmt_money(amount, precision=None, currency=None, format=None):
	# frappe/utils/data.py fmt_money at frappe v16.65.0 formats a number for display.
	del precision, currency, format
	return "0.00" if amount in (None, "") else str(amount)


def _(message, *args, **kwargs):
	del args, kwargs
	return message


class ValidationError(Exception):
	pass


class PermissionError(Exception):
	pass


def throw(msg, exc=ValidationError, title=None, **kwargs):
	# frappe/utils/messages.py throw at frappe v16.65.0 raises exc (default ValidationError).
	del title, kwargs
	if isinstance(exc, type):
		raise exc(str(msg))
	raise exc


def msgprint(*args, **kwargs):
	del args, kwargs


whitelisted = set()
guest_methods = set()


def whitelist(allow_guest=False, xss_safe=False, methods=None):
	# frappe/__init__.py whitelist at frappe v16.65.0: no role argument.
	del xss_safe, methods

	def inner(fn):
		whitelisted.add(fn)
		fn.whitelisted = True
		fn.allow_guest = allow_guest
		if allow_guest:
			guest_methods.add(fn)
		return fn

	return inner


def is_whitelisted(method):
	# frappe/__init__.py is_whitelisted at frappe v16.65.0 lines 485-496.
	# Guest is rejected. Any other session user is allowed. Roles are not read.
	is_guest = frappe.session.user == "Guest"
	if method not in whitelisted or (is_guest and method not in guest_methods):
		raise PermissionError(f"Function {method.__module__}.{method.__name__} is not whitelisted.")


def call(fn, *args, **kwargs):
	# frappe/__init__.py call at frappe v16.65.0: filter kwargs, then call. No permission check.
	import inspect

	params = inspect.signature(fn).parameters
	accepted = {key: value for key, value in kwargs.items() if key in params}
	return fn(*args, **accepted)


class Document:
	def __init__(self, *args, **kwargs):
		del args, kwargs
		self.flags = Flags()
		self.doctype = None
		self.name = None
		self.docstatus = 0
		self.meta = self
		self.owner = world.user

	def has_field(self, fieldname):
		del fieldname
		return False

	def get(self, key, default=None):
		if isinstance(key, str):
			return getattr(self, key, default)
		return default

	def set(self, key, value):
		setattr(self, key, value)
		return self

	def append(self, key, value):
		rows = getattr(self, key, None)
		if rows is None:
			rows = []
			setattr(self, key, rows)
		row = value if isinstance(value, _Dict) else _Dict(value)
		rows.append(row)
		return row

	def insert(self, ignore_permissions=None, **kwargs):
		del kwargs
		if ignore_permissions is not None:
			self.flags.ignore_permissions = ignore_permissions
		# frappe/model/document.py insert at frappe v16.65.0: validate runs, then db_insert.
		# hrms SalarySlip.validate (v16.60.3 line 152) calls calculate_net_pay before the row is written.
		if (
			self.doctype == "Salary Slip"
			and not self.flags.ignore_validate
			and hasattr(self, "validate")
		):
			self.validate()
		self.name = self.name or f"{self.doctype}-{len(world.writes) + 1}"
		world.writes.append((self.doctype, "insert", self.name))
		return self

	def save(self, ignore_permissions=None, **kwargs):
		del kwargs
		if ignore_permissions is not None:
			self.flags.ignore_permissions = ignore_permissions
		if (
			self.doctype == "Salary Slip"
			and not self.flags.ignore_validate
			and hasattr(self, "validate")
		):
			self.validate()
		self.name = self.name or f"{self.doctype}-{len(world.writes) + 1}"
		world.writes.append((self.doctype, "save", self.name))
		return self

	def submit(self):
		world.writes.append((self.doctype, "submit", self.name))
		self.docstatus = 1
		return self


def _employee_matches(filters):
	if not isinstance(filters, dict):
		return True
	branch = filters.get("reporting_branch")
	if branch and branch != EMPLOYEE["reporting_branch"]:
		return False
	status = filters.get("status")
	if status and status != EMPLOYEE["status"]:
		return False
	return True


def _employee_doc():
	doc = Document()
	doc.doctype = "Employee"
	doc.name = EMPLOYEE["name"]
	for key, value in EMPLOYEE.items():
		setattr(doc, key, value)
	return doc


def _settings_doc():
	doc = Document()
	doc.doctype = "PH Payroll Settings"
	doc.name = "PH-Acme"
	doc.company = "Acme"
	doc.computation_engine = world.engine
	doc.default_salary_structure = "PH Bimonthly"
	doc.freeze_payroll_voucher = 1 if world.engine == "Frappe HR Salary Slip" else 0
	doc.income_tax_enabled = 0
	doc.enable_13th_month = 0
	doc.include_special_in_13th_month_base = 0
	return doc


def db_exists(doctype, name=None):
	if doctype == "DocType":
		return name in {
			"Salary Slip",
			"Salary Structure Assignment",
			"PH Payroll Settings",
			"Employee",
			"Payroll Settings",
			"Payroll Voucher",
		}
	if doctype == "Salary Structure":
		return name in (None, "PH Bimonthly")
	if doctype == "Salary Structure Assignment":
		return False
	return False


def db_get_value(doctype, filters, fieldname="name", as_dict=False, **kwargs):
	del kwargs
	if doctype == "Employee" and _employee_matches(filters if isinstance(filters, dict) else {"name": filters}):
		if isinstance(fieldname, (list, tuple)):
			data = {field: EMPLOYEE.get(field) for field in fieldname}
			return _Dict(data) if as_dict else tuple(data[field] for field in fieldname)
		return EMPLOYEE.get(fieldname)
	if doctype == "PH Payroll Settings":
		return "PH-Acme"
	if doctype == "Salary Slip":
		return world.existing_slip
	if doctype == "Salary Structure":
		return "PH Bimonthly"
	return None


def db_sql(*args, **kwargs):
	del args, kwargs
	return []


def get_all(doctype, filters=None, fields=None, pluck=None, **kwargs):
	del fields, kwargs
	if doctype == "Employee" and _employee_matches(filters or {}):
		if pluck == "name":
			return [EMPLOYEE["name"]]
		return [_Dict(name=EMPLOYEE["name"], company=EMPLOYEE["company"])]
	return []


def get_doc(doctype, name=None, **kwargs):
	del kwargs
	if doctype == "Employee":
		return _employee_doc()
	if doctype == "PH Payroll Settings":
		return _settings_doc()
	if doctype == "Payroll Settings":
		return _settings_doc()
	if doctype == "Salary Slip":
		from phpayroll.overrides.salary_slip import PHSalarySlip

		doc = PHSalarySlip()
		doc.doctype = "Salary Slip"
		doc.name = name
		doc.employee = EMPLOYEE["name"]
		doc.company = EMPLOYEE["company"]
		doc.salary_structure = "PH Bimonthly"
		doc.start_date = world.slip_start
		doc.end_date = world.slip_end
		return doc
	doc = Document()
	doc.doctype = doctype
	doc.name = name
	return doc


def new_doc(doctype):
	if doctype == "Salary Slip":
		from phpayroll.overrides.salary_slip import PHSalarySlip

		doc = PHSalarySlip()
		doc.doctype = "Salary Slip"
		return doc
	doc = Document()
	doc.doctype = doctype
	return doc


def install_frappe():
	frappe_mod = types.ModuleType("frappe")
	frappe_mod.whitelist = whitelist
	frappe_mod.throw = throw
	frappe_mod.msgprint = msgprint
	frappe_mod._ = _
	frappe_mod._dict = _Dict
	frappe_mod.ValidationError = ValidationError
	frappe_mod.PermissionError = PermissionError
	frappe_mod.flags = Flags()
	frappe_mod.session = types.SimpleNamespace(user=world.user)
	frappe_mod.get_all = get_all
	frappe_mod.get_doc = get_doc
	frappe_mod.get_cached_doc = get_doc
	frappe_mod.get_single = lambda doctype: get_doc(doctype)
	frappe_mod.new_doc = new_doc
	frappe_mod.call = call
	frappe_mod.as_unicode = lambda value, encoding="utf-8": str(value)

	utils_mod = types.ModuleType("frappe.utils")
	utils_mod.getdate = getdate
	utils_mod.get_datetime = get_datetime
	utils_mod.add_days = add_days
	utils_mod.get_first_day = get_first_day
	utils_mod.get_last_day = get_last_day
	utils_mod.flt = flt
	utils_mod.cint = cint
	utils_mod.time_diff_in_hours = time_diff_in_hours
	utils_mod.fmt_money = fmt_money
	utils_mod._ = _

	defaults_mod = types.ModuleType("frappe.defaults")
	defaults_mod.get_user_default = lambda key: "Acme" if key == "Company" else None

	db_mod = types.SimpleNamespace(
		exists=db_exists,
		get_value=db_get_value,
		sql=db_sql,
		get_all=get_all,
		get_list=get_all,
	)
	frappe_mod.db = db_mod
	frappe_mod.defaults = defaults_mod
	frappe_mod.utils = utils_mod

	model_mod = types.ModuleType("frappe.model")
	document_mod = types.ModuleType("frappe.model.document")
	document_mod.Document = Document
	model_mod.document = document_mod

	sys.modules["frappe"] = frappe_mod
	sys.modules["frappe.utils"] = utils_mod
	sys.modules["frappe.defaults"] = defaults_mod
	sys.modules["frappe.model"] = model_mod
	sys.modules["frappe.model.document"] = document_mod

	# hrms v16.60.3 SalarySlip.validate calls calculate_net_pay with no span cap.
	hrms_ss = types.ModuleType("hrms.payroll.doctype.salary_slip.salary_slip")

	class SalarySlip(Document):
		def validate(self):
			self.calculate_net_pay()

		def calculate_net_pay(self, skip_tax_breakup_computation=False):
			del skip_tax_breakup_computation
			return None

	hrms_ss.SalarySlip = SalarySlip
	for name in (
		"hrms",
		"hrms.payroll",
		"hrms.payroll.doctype",
		"hrms.payroll.doctype.salary_slip",
	):
		sys.modules[name] = types.ModuleType(name)
	sys.modules["hrms.payroll.doctype.salary_slip.salary_slip"] = hrms_ss
	return frappe_mod


frappe = install_frappe()
world.slip_start = None
world.slip_end = None

from phpayroll.overrides.salary_slip import PHSalarySlip  # noqa: E402
from phpayroll.ph_payroll.doctype.payroll_voucher.payroll_voucher import (  # noqa: E402
	get_dates_between,
	populate_items,
	preview_payroll,
	run_payroll,
)
from phpayroll.ph_payroll.earnings import compute_period_pay, dates_between  # noqa: E402
from phpayroll.ph_payroll.payroll_run import prepare_salary_slips  # noqa: E402


def _inclusive_days(start, end):
	return (getdate(end) - getdate(start)).days + 1


LONG_START = "2000-01-01"
LONG_END = "2010-01-01"
MONTH_START = "2000-01-01"
MONTH_END = "2000-01-31"  # 31 inclusive days
OVER_START = "2000-01-01"
OVER_END = "2000-02-01"  # 32 inclusive days


class PayPeriodLimitTests(unittest.TestCase):
	def setUp(self):
		world.reset()
		frappe.session.user = world.user
		frappe.flags.ignore_payroll_period_lock = False
		world.slip_start = None
		world.slip_end = None

	def assert_refused_before_walk(self, callback):
		try:
			callback()
		except ValidationError as caught:
			self.assertEqual(
				world.writes,
				[],
				f"refused only after writing documents: {world.writes}; error was {caught}",
			)
			self.assertLessEqual(
				world.day_steps,
				MAX_INCLUSIVE_PAY_PERIOD_DAYS,
				f"walked {world.day_steps} days before refusing: {caught}",
			)
			return
		self.fail(
			f"accepted the range after {world.day_steps} day steps and writes {world.writes}"
		)

	def test_logged_in_user_may_call_whitelisted_method_guest_may_not(self):
		# Reachability of prepare_salary_slips: handler.is_whitelisted then frappe.call.
		self.assertIn(prepare_salary_slips, whitelisted)
		self.assertFalse(prepare_salary_slips.allow_guest)
		frappe.session.user = "Guest"
		with self.assertRaises(PermissionError):
			is_whitelisted(prepare_salary_slips)
		frappe.session.user = "employee.user@example.com"
		is_whitelisted(prepare_salary_slips)
		# call() does not consult roles. A normal cycle still runs for this user.
		result = call(
			prepare_salary_slips,
			date_from=MONTH_START,
			date_to=MONTH_END,
			branch="MAIN",
			company="Acme",
			cmd="phpayroll.ph_payroll.payroll_run.prepare_salary_slips",
		)
		self.assertEqual(result["count"], 1)
		self.assertEqual(world.day_steps, _inclusive_days(MONTH_START, MONTH_END))

	def test_dates_between_rejects_span_past_one_pay_cycle_before_walking(self):
		self.assertGreater(_inclusive_days(OVER_START, OVER_END), MAX_INCLUSIVE_PAY_PERIOD_DAYS)
		self.assert_refused_before_walk(lambda: dates_between(OVER_START, OVER_END))

	def test_dates_between_rejects_multi_year_span_before_walking(self):
		self.assertGreater(_inclusive_days(LONG_START, LONG_END), 365 * 5)
		self.assert_refused_before_walk(lambda: dates_between(LONG_START, LONG_END))

	def test_dates_between_allows_one_calendar_month(self):
		dates = dates_between(MONTH_START, MONTH_END)
		self.assertEqual(len(dates), MAX_INCLUSIVE_PAY_PERIOD_DAYS)
		self.assertEqual(world.day_steps, MAX_INCLUSIVE_PAY_PERIOD_DAYS)

	def test_compute_period_pay_rejects_multi_year_span_before_each_day(self):
		self.assert_refused_before_walk(
			lambda: compute_period_pay("EMP-0001", LONG_START, LONG_END, branch="MAIN")
		)

	def test_compute_period_pay_allows_one_calendar_month(self):
		totals = compute_period_pay("EMP-0001", MONTH_START, MONTH_END, branch="MAIN")
		self.assertEqual(len(totals["items"]), MAX_INCLUSIVE_PAY_PERIOD_DAYS)
		self.assertLessEqual(world.day_steps, MAX_INCLUSIVE_PAY_PERIOD_DAYS)

	def test_prepare_salary_slips_rejects_multi_year_span_before_any_write(self):
		self.assert_refused_before_walk(
			lambda: prepare_salary_slips(LONG_START, LONG_END, "MAIN", company="Acme")
		)

	def test_prepare_salary_slips_rejects_existing_slip_resave_before_any_write(self):
		world.existing_slip = "SAL-EXISTING"
		world.slip_start = LONG_START
		world.slip_end = LONG_END
		self.assert_refused_before_walk(
			lambda: prepare_salary_slips(LONG_START, LONG_END, "MAIN", company="Acme")
		)

	def test_prepare_salary_slips_allows_one_calendar_month_for_ordinary_user(self):
		result = prepare_salary_slips(MONTH_START, MONTH_END, "MAIN", company="Acme")
		self.assertEqual(result["count"], 1)
		self.assertTrue(any(entry[0] == "Salary Slip" for entry in world.writes))
		self.assertEqual(world.day_steps, MAX_INCLUSIVE_PAY_PERIOD_DAYS)

	def test_saved_salary_slip_calculation_rejects_multi_year_period_before_walking(self):
		slip = PHSalarySlip()
		slip.doctype = "Salary Slip"
		slip.employee = EMPLOYEE["name"]
		slip.company = EMPLOYEE["company"]
		slip.salary_structure = "PH Bimonthly"
		slip.start_date = LONG_START
		slip.end_date = LONG_END
		self.assert_refused_before_walk(slip.calculate_net_pay)

	def test_get_dates_between_rejects_span_past_one_pay_cycle_before_walking(self):
		self.assert_refused_before_walk(lambda: get_dates_between(OVER_START, OVER_END))
		world.day_steps = 0
		self.assert_refused_before_walk(lambda: get_dates_between(LONG_START, LONG_END))

	def test_get_dates_between_allows_one_calendar_month(self):
		dates = get_dates_between(MONTH_START, MONTH_END)
		self.assertEqual(len(dates), MAX_INCLUSIVE_PAY_PERIOD_DAYS)

	def test_populate_items_on_saved_voucher_rejects_multi_year_period_before_walking(self):
		# A voucher that already stores a huge period must not walk it on recompute.
		voucher = new_doc("Payroll Voucher")
		voucher.employee = EMPLOYEE["name"]
		voucher.date_from = LONG_START
		voucher.date_to = LONG_END
		voucher.branch = "MAIN"
		voucher.run_type = "Regular"
		self.assert_refused_before_walk(lambda: populate_items(voucher))

	def test_preview_payroll_rejects_multi_year_span_before_walking(self):
		world.engine = "PH Payroll Voucher"
		self.assert_refused_before_walk(lambda: preview_payroll(LONG_START, LONG_END, "MAIN"))

	def test_preview_payroll_allows_one_calendar_month(self):
		world.engine = "PH Payroll Voucher"
		rows = preview_payroll(MONTH_START, MONTH_END, "MAIN")
		self.assertEqual(len(rows), 1)
		self.assertEqual(rows[0]["employee"], EMPLOYEE["name"])
		self.assertLessEqual(world.day_steps, MAX_INCLUSIVE_PAY_PERIOD_DAYS)
		self.assertEqual(world.writes, [])

	def test_run_payroll_rejects_multi_year_span_before_any_write(self):
		world.engine = "PH Payroll Voucher"
		self.assert_refused_before_walk(lambda: run_payroll(LONG_START, LONG_END, "MAIN", dry_run=0))


if __name__ == "__main__":
	unittest.main()
