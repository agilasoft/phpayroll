# Copyright (c) 2026, Agilasoft Technologies Inc. and contributors
# For license information, please see license.txt

"""Unapproved cash-advance liquidations must not increase pay.

Employee Self Service can save a Cash Advance draft (the DocType grants
create and write, and not submit). Liquidation amounts are Currency fields
without non_negative, so a negative amount is stored.

These tests run the two payroll engines that turn those rows into net pay:

* Frappe HR Salary Slip: ``PHSalarySlip.calculate_net_pay`` ->
  ``compute_period_pay`` -> ``cash_advance_for_date``. Net pay is then
  ``gross - deductions``, the formula in Frappe HR
  ``hrms/payroll/doctype/salary_slip/salary_slip.py`` ``set_net_pay`` and
  ``get_component_totals`` at commit 5853ecbd9564134305cd8ea47323f2c273f4840a
  (version-16, requires Frappe >=16.60,<17).
* PH Payroll Voucher (the default engine): ``preview_payroll`` ->
  ``populate_items`` -> ``fetch_cash_advance``. Official Business and Leave
  days call the same ``fetch_cash_advance`` and the same net-pay subtraction.

``get_all`` applies only the filters it is given and does not add a
docstatus predicate (Frappe v16.65.0 ``frappe.get_all`` and
``DatabaseQuery.execute``). The in-memory query below does the same.

The tests fail while a draft, cancelled, or negative liquidation changes
net pay. They pass once only submitted, positive liquidations are deducted.
"""

from __future__ import annotations

import datetime
import json
import sys
import types
import unittest
from pathlib import Path


EMPLOYEE = "EMP-1"
OTHER_EMPLOYEE = "EMP-OTHER"
COMPANY = "Acme"
BRANCH = "BR-1"
PAY_DATE = "2026-01-15"
HOUR_IN = "2026-01-15 09:00:00"
HOUR_OUT = "2026-01-15 17:00:00"

# hrms/payroll/utils.py line 48 at 5853ecbd9564134305cd8ea47323f2c273f4840a
COMPONENT_PARENTFIELDS = ("earnings", "deductions", "employer_contributions")

STORE: dict[str, list[dict]] = {}
EXISTING_DOCTYPES = {
	"Employee",
	"Cash Advance",
	"Cash Advance Liquidation",
	"PH Payroll Settings",
	"Payroll Settings",
	"Payroll Voucher",
	"Salary Slip",
	"Time In",
	"Time Out",
	"Manual Payroll Entry",
	"Leave",
	"Incentive Scheme",
	"Manual Attendance",
}


class _dict(dict):
	"""Attribute access for rows, matching ``frappe._dict`` for fields that are read."""

	def __getattr__(self, key):
		try:
			return self[key]
		except KeyError as exc:
			raise AttributeError(key) from exc

	def __setattr__(self, key, value):
		self[key] = value


class Meta:
	def has_field(self, _name):
		return False

	def get_field(self, _name):
		return None


class ComponentRow(_dict):
	"""Salary detail row. Currency precision follows Frappe's currency default of 2."""

	def __init__(self, values=None):
		super().__init__(values or {})
		self.setdefault("do_not_include_in_total", 0)

	def precision(self, _fieldname, parentfield=None):
		return 2


class Document:
	def __init__(self, *args, **kwargs):
		self.doctype = kwargs.get("doctype")
		self.meta = Meta()
		self.flags = _dict()
		self.earnings = []
		self.deductions = []
		self.employer_contributions = []

	def get(self, key, default=None):
		if isinstance(key, str):
			return getattr(self, key, default)
		return default

	def set(self, key, value):
		setattr(self, key, value)

	def append(self, field, values=None):
		row = ComponentRow(values or {})
		rows = getattr(self, field, None)
		if rows is None:
			rows = []
			setattr(self, field, rows)
		rows.append(row)
		return row

	def precision(self, _fieldname, parentfield=None):
		return 2

	def set_net_total_in_words(self):
		return None


def _as_date(value):
	if isinstance(value, datetime.datetime):
		return value.date()
	if isinstance(value, datetime.date):
		return value
	if isinstance(value, str):
		try:
			return datetime.date.fromisoformat(value[:10])
		except ValueError:
			return None
	return None


def _cmp(value):
	as_date = _as_date(value)
	if as_date is not None and not isinstance(value, (int, float)):
		return as_date
	return value


def _eq(actual, expected):
	if _as_date(actual) is not None and _as_date(expected) is not None and not isinstance(
		actual, (int, float)
	):
		if isinstance(expected, (datetime.date, datetime.datetime)) or (
			isinstance(expected, str) and len(expected) >= 10 and expected[4:5] == "-"
		):
			return _as_date(actual) == _as_date(expected)
	return actual == expected


def _matches(row, filters):
	if not filters:
		return True
	for field, cond in filters.items():
		actual = row.get(field)
		if isinstance(cond, (list, tuple)):
			op, expected = cond[0], cond[1]
			if op in ("=", "=="):
				ok = _eq(actual, expected)
			elif op in ("!=", "<>"):
				ok = not _eq(actual, expected)
			elif op == "<":
				ok = _cmp(actual) < _cmp(expected)
			elif op == ">":
				ok = _cmp(actual) > _cmp(expected)
			elif op == "<=":
				ok = _cmp(actual) <= _cmp(expected)
			elif op == ">=":
				ok = _cmp(actual) >= _cmp(expected)
			elif op == "in":
				ok = actual in expected
			elif op == "not in":
				ok = actual not in expected
			elif op == "between":
				lo, hi = expected
				ok = _cmp(lo) <= _cmp(actual) <= _cmp(hi)
			else:
				raise AssertionError(f"filter operator {op} is not implemented in the test query")
		else:
			ok = _eq(actual, cond)
		if not ok:
			return False
	return True


def get_all(doctype, filters=None, fields=None, pluck=None, limit=None, **kwargs):
	"""Same contract as Frappe ``get_all``: honor filters only, ignore permissions, no implicit docstatus."""
	rows = [_dict(dict(row)) for row in STORE.get(doctype, []) if _matches(row, filters)]
	cap = limit or kwargs.get("limit_page_length") or None
	if cap:
		rows = rows[: int(cap)]
	if pluck:
		return [row.get(pluck) for row in rows]
	if fields and fields != "*":
		names = [fields] if isinstance(fields, str) else list(fields)
		if names != ["*"]:
			return [_dict({name: row.get(name) for name in names}) for row in rows]
	return rows


def get_value(doctype, filters, fieldname="name", as_dict=False, **kwargs):
	if isinstance(filters, str):
		found = [row for row in STORE.get(doctype, []) if row.get("name") == filters]
	else:
		found = [row for row in STORE.get(doctype, []) if _matches(row, filters)]
	if not found:
		return None
	row = found[0]
	if isinstance(fieldname, (list, tuple)):
		if as_dict:
			return _dict({name: row.get(name) for name in fieldname})
		return tuple(row.get(name) for name in fieldname)
	return row.get(fieldname)


def exists(doctype, name=None):
	if doctype == "DocType":
		return name in EXISTING_DOCTYPES
	if isinstance(name, dict):
		return any(_matches(row, name) for row in STORE.get(doctype, []))
	if name is None:
		return doctype in STORE
	return any(row.get("name") == name for row in STORE.get(doctype, []))


def get_doc(doctype, name=None, **kwargs):
	if isinstance(name, dict):
		for row in STORE.get(doctype, []):
			if _matches(row, name):
				return _dict(dict(row))
		raise KeyError((doctype, name))
	if name is None and doctype in STORE:
		rows = STORE[doctype]
		if rows:
			return _dict(dict(rows[0]))
	for row in STORE.get(doctype, []):
		if row.get("name") == name:
			return _dict(dict(row))
	raise KeyError((doctype, name))


def flt(s, precision=None, rounding_method=None):
	"""``frappe.utils.data.flt`` from Frappe v16.65.0. None and bad input become 0."""
	if s is None:
		return 0.0
	if isinstance(s, str):
		s = s.replace(",", "")
	try:
		num = float(s)
		if precision is not None:
			num = rounded(num, precision, rounding_method)
	except Exception:
		num = 0.0
	return num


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


def rounded(num, precision=0, rounding_method=None):
	"""Banker's Rounding (legacy), the Frappe v16.65.0 default when System Settings is unset."""
	precision = cint(precision)
	rounding_method = rounding_method or "Banker's Rounding (legacy)"
	if rounding_method != "Banker's Rounding (legacy)":
		raise RuntimeError(rounding_method)
	multiplier = 10**precision
	num = round(num * multiplier if precision else num, 8)
	floor_num = __import__("math").floor(num)
	decimal_part = num - floor_num
	if not precision and decimal_part == 0.5:
		num = floor_num if (floor_num % 2 == 0) else floor_num + 1
	elif decimal_part == 0.5:
		num = floor_num + 1
	else:
		num = round(num)
	return (num / multiplier) if precision else num


def getdate(string_date=None, parse_day_first=False):
	if not string_date:
		return datetime.date.today()
	if isinstance(string_date, datetime.datetime):
		return string_date.date()
	if isinstance(string_date, datetime.date):
		return string_date
	return datetime.date.fromisoformat(str(string_date)[:10])


def get_datetime(datetime_str=None):
	if datetime_str is None:
		return datetime.datetime.now()
	if isinstance(datetime_str, datetime.datetime):
		return datetime_str
	if isinstance(datetime_str, datetime.date):
		return datetime.datetime.combine(datetime_str, datetime.time())
	text = str(datetime_str).replace(" ", "T")
	return datetime.datetime.fromisoformat(text)


def time_diff_in_hours(end, start):
	return round(float((get_datetime(end) - get_datetime(start)).total_seconds()) / 3600, 6)


def add_days(date, days):
	return getdate(date) + datetime.timedelta(days=int(days))


def get_first_day(date):
	day = getdate(date)
	return day.replace(day=1)


def get_last_day(date):
	day = getdate(date)
	if day.month == 12:
		next_month = day.replace(year=day.year + 1, month=1, day=1)
	else:
		next_month = day.replace(month=day.month + 1, day=1)
	return next_month - datetime.timedelta(days=1)


def throw(msg, exc=None, title=None, **kwargs):
	raise RuntimeError(str(msg))


def whitelist(*args, **kwargs):
	if args and callable(args[0]) and len(args) == 1 and not kwargs:
		return args[0]

	def deco(fn):
		return fn

	return deco


def install_frappe_stub():
	if "frappe" in sys.modules and getattr(sys.modules["frappe"], "_cash_advance_stub", False):
		return
	frappe = types.ModuleType("frappe")
	frappe._cash_advance_stub = True
	frappe._dict = _dict
	frappe.flags = _dict()
	frappe.whitelist = whitelist
	frappe.throw = throw
	frappe._ = lambda msg, *a, **k: msg
	frappe.msgprint = lambda *a, **k: None
	frappe.get_all = get_all
	frappe.get_doc = get_doc
	frappe.get_cached_doc = get_doc
	frappe.get_single = lambda doctype: get_doc(doctype, doctype)
	frappe.new_doc = lambda doctype: Document(doctype=doctype)
	frappe.cint = cint
	frappe.get_system_settings = lambda key: (
		"Banker's Rounding (legacy)" if key == "rounding_method" else None
	)

	utils = types.ModuleType("frappe.utils")
	utils.flt = flt
	utils.cint = cint
	utils.rounded = rounded
	utils.getdate = getdate
	utils.get_datetime = get_datetime
	utils.time_diff_in_hours = time_diff_in_hours
	utils.add_days = add_days
	utils.get_first_day = get_first_day
	utils.get_last_day = get_last_day
	utils.fmt_money = lambda value, *a, **k: str(value)
	frappe.utils = utils

	database = types.ModuleType("frappe.database")
	db = types.SimpleNamespace(
		get_all=get_all,
		get_list=get_all,
		get_value=get_value,
		exists=exists,
		sql=lambda *a, **k: [],
		get_single_value=lambda doctype, field: get_value(doctype, doctype, field),
	)
	frappe.db = db
	database.database = types.ModuleType("frappe.database.database")

	model = types.ModuleType("frappe.model")
	document_mod = types.ModuleType("frappe.model.document")
	document_mod.Document = Document
	model.document = document_mod

	defaults = types.ModuleType("frappe.defaults")
	defaults.get_user_default = lambda key: COMPANY if key == "Company" else None
	frappe.defaults = defaults

	sys.modules["frappe"] = frappe
	sys.modules["frappe.utils"] = utils
	sys.modules["frappe.database"] = database
	sys.modules["frappe.database.database"] = database.database
	sys.modules["frappe.model"] = model
	sys.modules["frappe.model.document"] = document_mod
	sys.modules["frappe.defaults"] = defaults


install_frappe_stub()

from phpayroll.overrides.salary_slip import PHSalarySlip  # noqa: E402
from phpayroll.ph_payroll.constants import BASIC_PAY, CASH_ADVANCE, ENGINE_HRMS, ENGINE_LEGACY  # noqa: E402
from phpayroll.ph_payroll.doctype.payroll_voucher.payroll_voucher import (  # noqa: E402
	fetch_cash_advance,
	preview_payroll,
)


def set_net_pay(self):
	"""Copied from hrms salary_slip.py lines 972-987 at 5853ecbd9564134305cd8ea47323f2c273f4840a."""
	self.total_deduction = self.get_component_totals("deductions")
	self.base_total_deduction = flt(
		flt(self.total_deduction) * flt(self.exchange_rate), self.precision("base_total_deduction")
	)
	self.net_pay = flt(self.gross_pay) - (
		flt(self.total_deduction) + flt(self.get("total_loan_repayment"))
	)
	self.rounded_total = rounded(self.net_pay)
	self.base_net_pay = flt(flt(self.net_pay) * flt(self.exchange_rate), self.precision("base_net_pay"))
	self.base_rounded_total = flt(rounded(self.base_net_pay), self.precision("base_net_pay"))
	if self.hour_rate:
		self.base_hour_rate = flt(
			flt(self.hour_rate) * flt(self.exchange_rate), self.precision("base_hour_rate")
		)
	self.set_net_total_in_words()


def get_component_totals(self, component_type, depends_on_payment_days=0):
	"""Copied from hrms salary_slip.py lines 2294-2309 at 5853ecbd9564134305cd8ea47323f2c273f4840a."""
	total = 0.0
	components = self.get(component_type) or []

	for d in components:
		if d.do_not_include_in_total:
			continue

		if depends_on_payment_days:
			amount = self.get_amount_based_on_payment_days(d)[0]
		else:
			amount = flt(d.amount, d.precision("amount"))

		total += amount

	return total


def set_precision_for_component_amounts(self):
	"""Copied from hrms salary_slip.py lines 1922-1925 at 5853ecbd9564134305cd8ea47323f2c273f4840a."""
	for component_type in COMPONENT_PARENTFIELDS:
		for component_row in self.get(component_type):
			component_row.amount = flt(component_row.amount, component_row.precision("amount"))


PHSalarySlip.set_net_pay = set_net_pay
PHSalarySlip.get_component_totals = get_component_totals
PHSalarySlip.set_precision_for_component_amounts = set_precision_for_component_amounts


def _reset(engine):
	STORE.clear()
	STORE["Employee"] = [
		{
			"name": EMPLOYEE,
			"employee_name": "Pat Employee",
			"company": COMPANY,
			"status": "Active",
			"reporting_branch": BRANCH,
			"basic_hours": 8,
			"hourly_rate": 100,
			"allow_incentive": 0,
			"sss_contribution": 0,
			"phic_contribution": 0,
			"hdmf_contribution": 0,
			"is_mwe": 0,
		},
		{
			"name": OTHER_EMPLOYEE,
			"employee_name": "Other Employee",
			"company": COMPANY,
			"status": "Active",
			"reporting_branch": "BR-OTHER",
			"basic_hours": 8,
			"hourly_rate": 100,
			"allow_incentive": 0,
			"sss_contribution": 0,
			"phic_contribution": 0,
			"hdmf_contribution": 0,
			"is_mwe": 0,
		},
	]
	STORE["PH Payroll Settings"] = [
		{
			"name": COMPANY,
			"company": COMPANY,
			"computation_engine": engine,
			"freeze_payroll_voucher": 1 if engine == ENGINE_HRMS else 0,
		}
	]
	STORE["Payroll Settings"] = [
		{
			"name": "Payroll Settings",
			"income_tax_enabled": 0,
			"enable_night_differential": 0,
			"enable_13th_month": 0,
		}
	]
	STORE["Time In"] = [
		{"name": "TI-1", "employee": EMPLOYEE, "date": PAY_DATE, "time": HOUR_IN, "branch": BRANCH}
	]
	STORE["Time Out"] = [{"name": "TO-1", "employee": EMPLOYEE, "date": PAY_DATE, "time": HOUR_OUT}]
	STORE["Cash Advance"] = [
		{
			"name": "CA-DECOY",
			"employee": OTHER_EMPLOYEE,
			"docstatus": 0,
			"type": "Cash Advance",
			"purpose": "other employee",
			"amount": -100000,
		}
	]
	STORE["Cash Advance Liquidation"] = [
		{
			"name": "CAL-DECOY",
			"parent": "CA-DECOY",
			"parenttype": "Cash Advance",
			"date": PAY_DATE,
			"amount": -100000,
			"docstatus": 0,
		}
	]


def _add_advance(name, employee, docstatus, amount, date=PAY_DATE):
	STORE["Cash Advance"].append(
		{
			"name": name,
			"employee": employee,
			"docstatus": docstatus,
			"type": "Cash Advance",
			"purpose": name,
			"amount": amount,
		}
	)
	STORE["Cash Advance Liquidation"].append(
		{
			"name": name + "-L",
			"parent": name,
			"parenttype": "Cash Advance",
			"date": date,
			"amount": amount,
			"docstatus": docstatus,
		}
	)


def _salary_slip_net():
	slip = PHSalarySlip()
	slip.employee = EMPLOYEE
	slip.company = COMPANY
	slip.start_date = PAY_DATE
	slip.end_date = PAY_DATE
	slip.salary_structure = None
	slip.exchange_rate = 1
	slip.hour_rate = 0
	slip.posting_date = PAY_DATE
	slip.calculate_net_pay()
	return flt(slip.net_pay), flt(slip.component_amount("earnings", BASIC_PAY)), flt(
		slip.component_amount("deductions", CASH_ADVANCE)
	)


def _voucher_net():
	rows = preview_payroll(PAY_DATE, PAY_DATE, BRANCH)
	row = rows[0]
	return flt(row["net_pay"]), flt(row["total_basic_pay"])


class TestUnapprovedCashAdvancePay(unittest.TestCase):
	def test_employee_self_service_can_save_a_draft_with_a_negative_liquidation(self):
		"""The shipped DocType is what lets an employee store the row payroll later reads."""
		root = Path(__file__).resolve().parents[1]
		cash_advance = json.loads((root / "ph_payroll/doctype/cash_advance/cash_advance.json").read_text())
		liquidation = json.loads(
			(root / "ph_payroll/doctype/cash_advance_liquidation/cash_advance_liquidation.json").read_text()
		)
		ess = next(perm for perm in cash_advance["permissions"] if perm["role"] == "Employee Self Service")
		self.assertEqual(ess.get("create"), 1)
		self.assertEqual(ess.get("write"), 1)
		self.assertNotEqual(ess.get("submit"), 1)
		self.assertEqual(cash_advance.get("is_submittable"), 1)
		for doctype in (cash_advance, liquidation):
			for field in doctype["fields"]:
				if field.get("fieldname") == "amount":
					self.assertNotEqual(field.get("non_negative"), 1)
					self.assertEqual(field.get("fieldtype"), "Currency")

	def test_salary_slip_net_pay_ignores_unapproved_and_negative_liquidations(self):
		earned, _basic, _deduction = self._slip([])
		self.assertGreater(earned, 0, "the pay period produced no wages to protect")

		cases = {
			"draft negative": ([("CA-DRAFT", 0, -500)], earned),
			"cancelled negative": ([("CA-CAN", 2, -500)], earned),
			"submitted negative": ([("CA-NEG", 1, -500)], earned),
			"draft positive": ([("CA-DRAFT-POS", 0, 100)], earned),
			"cancelled positive": ([("CA-CAN-POS", 2, 100)], earned),
			"submitted positive": ([("CA-OK", 1, 100)], earned - 100),
			"submitted positive plus draft negative": (
				[("CA-OK", 1, 100), ("CA-DRAFT", 0, -500)],
				earned - 100,
			),
		}
		for label, (advances, expected) in cases.items():
			with self.subTest(case=label):
				net, basic, deduction = self._slip(advances)
				self.assertAlmostEqual(basic, earned)
				self.assertAlmostEqual(net, expected)
				self.assertGreaterEqual(deduction, 0)
				self.assertLessEqual(net, earned)

	def test_payroll_voucher_net_pay_ignores_unapproved_and_negative_liquidations(self):
		earned, _basic = self._voucher([])
		self.assertGreater(earned, 0, "the pay period produced no wages to protect")

		cases = {
			"draft negative": ([("CA-DRAFT", 0, -500)], earned),
			"cancelled negative": ([("CA-CAN", 2, -500)], earned),
			"submitted negative": ([("CA-NEG", 1, -500)], earned),
			"draft positive": ([("CA-DRAFT-POS", 0, 100)], earned),
			"cancelled positive": ([("CA-CAN-POS", 2, 100)], earned),
			"submitted positive": ([("CA-OK", 1, 100)], earned - 100),
			"submitted positive plus draft negative": (
				[("CA-OK", 1, 100), ("CA-DRAFT", 0, -500)],
				earned - 100,
			),
		}
		for label, (advances, expected) in cases.items():
			with self.subTest(case=label):
				net, basic = self._voucher(advances)
				self.assertAlmostEqual(basic, earned)
				self.assertAlmostEqual(net, expected)
				self.assertLessEqual(net, earned)

	def test_fetch_cash_advance_skips_unsubmitted_and_non_positive_amounts(self):
		"""Official Business and Leave days pay whatever ``fetch_cash_advance`` returns."""
		_reset(ENGINE_LEGACY)
		_add_advance("CA-DRAFT", EMPLOYEE, 0, -500)
		_add_advance("CA-CAN", EMPLOYEE, 2, -250)
		_add_advance("CA-NEG", EMPLOYEE, 1, -125)
		_add_advance("CA-DRAFT-POS", EMPLOYEE, 0, 40)
		_add_advance("CA-OK", EMPLOYEE, 1, 100)
		voucher = Document()
		total = fetch_cash_advance(EMPLOYEE, getdate(PAY_DATE), voucher)
		self.assertAlmostEqual(flt(total), 100)
		for row in voucher.deductions:
			self.assertGreater(flt(row.amount), 0)
			self.assertEqual(row.reference_no, "CA-OK")

	def _slip(self, advances):
		_reset(ENGINE_HRMS)
		for name, docstatus, amount in advances:
			_add_advance(name, EMPLOYEE, docstatus, amount)
		return _salary_slip_net()

	def _voucher(self, advances):
		_reset(ENGINE_LEGACY)
		for name, docstatus, amount in advances:
			_add_advance(name, EMPLOYEE, docstatus, amount)
		return _voucher_net()


if __name__ == "__main__":
	unittest.main()
