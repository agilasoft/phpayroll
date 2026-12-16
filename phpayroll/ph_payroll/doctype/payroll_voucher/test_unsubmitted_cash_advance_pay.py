# -*- coding: utf-8 -*-
# Copyright (c) 2026, Agilasoft Technologies Inc. and Contributors
# See license.txt
"""Payroll must not pay unapproved cash-advance liquidations.

Employee Self Service can save a Cash Advance draft (create and write, no submit).
Payroll voucher net pay and the HRMS earnings bucket both subtract every liquidation
frappe.get_all returns for that employee and date. These tests drive that path and
require only submitted, positive liquidations to change pay. They fail while drafts,
cancelled advances, or negative amounts still change net pay or the bank file.
"""

from __future__ import unicode_literals

import datetime
import json
import sys
import types
import unittest
from pathlib import Path


PAY_DATE = datetime.date(2026, 6, 10)
BASIC_HOURS = 8
HOURLY_RATE = 100
GROSS = BASIC_HOURS * HOURLY_RATE  # one worked day, no OT, holiday, or statutory
BRANCH = "Main"
EMP_SELF = "EMP-SELF"
EMP_VICTIM = "EMP-VICTIM"


class ValidationError(Exception):
	pass


class Row:
	"""Attribute access like frappe._dict rows returned by get_all.

	Not a dict: Document fields such as `items` must not collide with dict.items.
	"""

	def __init__(self, *args, **kwargs):
		if args and isinstance(args[0], dict):
			self.__dict__.update(args[0])
		self.__dict__.update(kwargs)

	def get(self, key, default=None):
		return self.__dict__.get(key, default)

	def set(self, key, value):
		setattr(self, key, value)

	def setdefault(self, key, default):
		if key not in self.__dict__:
			setattr(self, key, default)
		return getattr(self, key)


class Voucher(Row):
	def __init__(self, employee):
		super().__init__(
			doctype="Payroll Voucher",
			name="PV-" + employee,
			employee=employee,
			employee_name=employee,
			date_from=PAY_DATE,
			date_to=PAY_DATE,
			branch=BRANCH,
			run_type="Regular",
			items=[],
			deductions=[],
			basic_hours=0,
			hourly_rate=0,
			allow_incentive=0,
		)

	def append(self, field, values=None):
		row = Row(**(values or {}))
		self.setdefault(field, []).append(row)
		return row


def _flt(value, precision=None):
	if value is None:
		return 0.0
	if isinstance(value, str):
		value = value.replace(",", "")
	try:
		number = float(value)
	except (TypeError, ValueError):
		return 0.0
	if precision is not None:
		number = round(number, precision)
	return number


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


def _getdate(value=None):
	if not value:
		return datetime.date.today()
	if isinstance(value, datetime.datetime):
		return value.date()
	if isinstance(value, datetime.date):
		return value
	return datetime.date.fromisoformat(str(value)[:10])


def _get_datetime(value=None):
	if value is None:
		return datetime.datetime.now()
	if isinstance(value, datetime.datetime):
		return value
	if isinstance(value, datetime.date):
		return datetime.datetime.combine(value, datetime.time())
	return datetime.datetime.fromisoformat(str(value))


def _add_days(value, days):
	return _getdate(value) + datetime.timedelta(days=int(days))


def _time_diff_in_hours(end, start):
	delta = _get_datetime(end) - _get_datetime(start)
	return round(delta.total_seconds() / 3600, 6)


def _get_first_day(value):
	day = _getdate(value)
	return day.replace(day=1)


def _get_last_day(value):
	day = _getdate(value)
	if day.month == 12:
		return datetime.date(day.year, 12, 31)
	return datetime.date(day.year, day.month + 1, 1) - datetime.timedelta(days=1)


def _norm(value):
	if isinstance(value, datetime.datetime):
		return value.date().isoformat()
	if isinstance(value, datetime.date):
		return value.isoformat()
	if isinstance(value, str) and len(value) == 10:
		try:
			datetime.date.fromisoformat(value)
			return value
		except ValueError:
			return value
	return value


def _compare(actual, operator, expected):
	left = _norm(actual)
	op = (operator or "=").lower()
	if op in ("=", "=="):
		return left == _norm(expected)
	if op == "!=":
		return left != _norm(expected)
	if op == "<":
		return left < _norm(expected)
	if op == ">":
		return left > _norm(expected)
	if op == "<=":
		return left <= _norm(expected)
	if op == ">=":
		return left >= _norm(expected)
	if op == "in":
		return left in {_norm(item) for item in expected}
	if op == "between":
		low, high = expected
		return _norm(low) <= left <= _norm(high)
	raise AssertionError("unhandled filter operator " + op)


def _matches(row, filters):
	if not filters:
		return True
	for field, value in filters.items():
		if isinstance(value, (list, tuple)) and value and isinstance(value[0], str):
			operator, expected = value[0], value[1]
		else:
			operator, expected = "=", value
		if not _compare(row.get(field), operator, expected):
			return False
	return True


class PayrollDb:
	"""In-memory stand-in for frappe.get_all equality filters.

	Mirrors frappe 16.65.0 get_all: ignore_permissions is forced on, and
	DatabaseQuery/get_query apply only the filters the caller passed. No
	docstatus predicate is added unless the caller includes one.
	"""

	def __init__(self):
		self.rows = []
		self.messages = []
		self.calls = []

	def add(self, doctype, **fields):
		row = Row(doctype=doctype, **fields)
		self.rows.append(row)
		return row

	def get_all(self, doctype, filters=None, fields=None, pluck=None, limit=None,
		limit_page_length=None, ignore_permissions=None, order_by=None, **kwargs):
		self.calls.append((doctype, filters, ignore_permissions))
		matched = [row for row in self.rows if row.get("doctype") == doctype and _matches(row, filters)]
		cap = limit if limit is not None else limit_page_length
		if cap:
			matched = matched[: int(cap)]
		if pluck:
			return [row.get(pluck) for row in matched]
		return matched

	get_list = get_all

	def get_value(self, doctype, filters, fieldname="name", as_dict=False, **kwargs):
		query = filters if isinstance(filters, dict) else {"name": filters}
		rows = self.get_all(doctype, filters=query)
		if not rows:
			return None
		row = rows[0]
		if isinstance(fieldname, (list, tuple)):
			if as_dict:
				return Row(**{name: row.get(name) for name in fieldname})
			return tuple(row.get(name) for name in fieldname)
		if as_dict:
			return Row(**{fieldname: row.get(fieldname)})
		return row.get(fieldname)

	def exists(self, doctype, name=None):
		if doctype == "DocType":
			return any(row.get("doctype") == "DocType" and row.get("name") == name for row in self.rows)
		if name is None:
			return any(row.get("doctype") == doctype for row in self.rows)
		return any(row.get("doctype") == doctype and row.get("name") == name for row in self.rows)

	def sql(self, query, values=None, as_dict=None, **kwargs):
		return []


DB = PayrollDb()


def _throw(message, exc=None, title=None):
	raise (exc or ValidationError)(message)


def _msgprint(message, title=None, **kwargs):
	DB.messages.append((title, str(message)))


def _whitelist(*args, **kwargs):
	def decorator(fn):
		return fn

	if len(args) == 1 and callable(args[0]) and not kwargs:
		return args[0]
	return decorator


class Document:
	def __init__(self, *args, **kwargs):
		self.flags = Row()
		self.liquidations = []

	def get(self, key, default=None):
		return getattr(self, key, default)

	def validate(self):
		return None


def _install_frappe():
	if "frappe" in sys.modules and getattr(sys.modules["frappe"], "_phpayroll_test_shim", False):
		return
	frappe_mod = types.ModuleType("frappe")
	frappe_mod._phpayroll_test_shim = True
	utils = types.ModuleType("frappe.utils")
	utils.flt = _flt
	utils.cint = _cint
	utils.getdate = _getdate
	utils.get_datetime = _get_datetime
	utils.add_days = _add_days
	utils.time_diff_in_hours = _time_diff_in_hours
	utils.get_first_day = _get_first_day
	utils.get_last_day = _get_last_day
	utils.sbool = lambda value: value
	utils.fmt_money = lambda value, *args, **kwargs: str(value)
	model = types.ModuleType("frappe.model")
	document_mod = types.ModuleType("frappe.model.document")
	document_mod.Document = Document
	model.document = document_mod
	defaults = types.ModuleType("frappe.defaults")
	defaults.get_user_default = lambda key: None
	frappe_mod.utils = utils
	frappe_mod.model = model
	frappe_mod.defaults = defaults
	frappe_mod.db = DB
	frappe_mod.get_all = DB.get_all
	frappe_mod.get_list = DB.get_list
	frappe_mod._ = lambda text, *args, **kwargs: text
	frappe_mod._dict = Row
	frappe_mod.whitelist = _whitelist
	frappe_mod.throw = _throw
	frappe_mod.msgprint = _msgprint
	frappe_mod.flags = Row()
	frappe_mod.ValidationError = ValidationError
	frappe_mod.PermissionError = ValidationError
	frappe_mod.session = Row(user="ess-user@example.com")
	frappe_mod.response = {}
	frappe_mod.bold = lambda value: value

	def get_doc(doctype, name=None, ignore_permissions=None, **kwargs):
		if isinstance(name, dict):
			rows = DB.get_all(doctype, filters=name, limit=1)
			if not rows:
				raise ValidationError("missing " + doctype)
			return rows[0]
		for row in DB.rows:
			if row.get("doctype") == doctype and row.get("name") == name:
				return row
		raise ValidationError("missing " + doctype + " " + str(name))

	def get_single(doctype):
		for row in DB.rows:
			if row.get("doctype") == doctype:
				return row
		return Row(doctype=doctype)

	frappe_mod.get_doc = get_doc
	frappe_mod.get_cached_doc = get_doc
	frappe_mod.get_single = get_single
	sys.modules["frappe"] = frappe_mod
	sys.modules["frappe.utils"] = utils
	sys.modules["frappe.model"] = model
	sys.modules["frappe.model.document"] = document_mod
	sys.modules["frappe.defaults"] = defaults


_install_frappe()

import frappe  # noqa: E402

from phpayroll.ph_payroll.doctype.bank_payment_template.bank_payment_template import (  # noqa: E402
	export_payroll_bank_file,
)
from phpayroll.ph_payroll.doctype.cash_advance.cash_advance import CashAdvance  # noqa: E402
from phpayroll.ph_payroll.doctype.payroll_voucher.payroll_voucher import (  # noqa: E402
	fetch_cash_advance,
	populate_items,
)
from phpayroll.ph_payroll.earnings import compute_period_pay  # noqa: E402


def _reset_db():
	DB.rows.clear()
	DB.messages.clear()
	DB.calls.clear()
	frappe.response = {}
	for name in ("Employee", "Cash Advance", "Cash Advance Liquidation", "Time In", "Time Out",
		"Payroll Voucher", "Payroll Settings", "Bank Payment Template", "Manual Payroll Entry"):
		DB.add("DocType", name=name)
	for employee in (EMP_SELF, EMP_VICTIM):
		DB.add(
			"Employee",
			name=employee,
			employee_name=employee,
			basic_hours=BASIC_HOURS,
			hourly_rate=HOURLY_RATE,
			allow_incentive=0,
			hdmf_contribution=0,
			sss_contribution=0,
			phic_contribution=0,
			is_mwe=0,
			company="Acme",
			reporting_branch=BRANCH,
		)
		DB.add(
			"Time In",
			name="IN-" + employee,
			employee=employee,
			date=PAY_DATE,
			time=datetime.datetime(2026, 6, 10, 8, 0, 0),
			branch=BRANCH,
		)
		DB.add(
			"Time Out",
			name="OUT-" + employee,
			employee=employee,
			date=PAY_DATE,
			time=datetime.datetime(2026, 6, 10, 16, 0, 0),
		)
	DB.add(
		"Payroll Settings",
		name="Payroll Settings",
		income_tax_enabled=0,
		time_rounding_minutes=0,
		time_minimum_paid_hours=0,
		unpaid_break_minutes_per_day=0,
		enable_night_differential=0,
		apply_rest_day_sunday=0,
	)
	DB.add(
		"Bank Payment Template",
		name="BDO",
		column_map=json.dumps(["employee", "net_pay"]),
		delimiter=",",
		include_header=0,
	)


def _save_cash_advance(name, employee, docstatus, amount):
	"""Rows a Cash Advance insert writes: parent plus liquidation child, any docstatus."""
	DB.add(
		"Cash Advance",
		name=name,
		employee=employee,
		docstatus=docstatus,
		type="Cash Advance",
		purpose="filed by employee",
	)
	DB.add(
		"Cash Advance Liquidation",
		name=name + "-L1",
		parent=name,
		parenttype="Cash Advance",
		parentfield="liquidations",
		date=PAY_DATE,
		amount=amount,
		docstatus=docstatus,
	)


def _payroll_errors():
	return [message for title, message in DB.messages if title == "Error" or message.startswith("Error")]


def _run_voucher(employee):
	voucher = Voucher(employee)
	populate_items(voucher)
	DB.add(
		"Payroll Voucher",
		name=voucher.name,
		employee=voucher.employee,
		employee_name=voucher.employee_name,
		branch=voucher.branch,
		date_to=voucher.date_to,
		net_pay=voucher.net_pay,
		taxable_income=getattr(voucher, "taxable_income", 0),
		tax=getattr(voucher, "tax", 0),
	)
	return voucher


class TestUnsubmittedCashAdvancePay(unittest.TestCase):
	def setUp(self):
		_reset_db()

	def _assert_pay(self, voucher, expected_net, expected_deduction_refs):
		self.assertEqual(_payroll_errors(), [])
		self.assertEqual(len(voucher.items), 1)
		self.assertAlmostEqual(_flt(voucher.total_basic_pay), GROSS)
		self.assertAlmostEqual(_flt(voucher.net_pay), expected_net)
		self.assertAlmostEqual(_flt(voucher.less_cash_advance), GROSS - expected_net)
		refs = [row.reference_no for row in voucher.deductions]
		self.assertEqual(refs, expected_deduction_refs)

	def test_submitted_positive_liquidation_is_deducted_from_net_pay(self):
		_save_cash_advance("CA-SUBMITTED", EMP_SELF, docstatus=1, amount=200)
		voucher = _run_voucher(EMP_SELF)
		self._assert_pay(voucher, GROSS - 200, ["CA-SUBMITTED"])

	def test_draft_negative_liquidation_does_not_increase_net_pay(self):
		_save_cash_advance("CA-DRAFT-NEG", EMP_SELF, docstatus=0, amount=-5000)
		returned = fetch_cash_advance(EMP_SELF, PAY_DATE, voucher=None)
		voucher = _run_voucher(EMP_SELF)
		export_payroll_bank_file("BDO", [voucher.name])
		content = frappe.response["filecontent"]
		self.assertEqual(content, EMP_SELF + "," + str(_flt(GROSS)))
		self.assertGreaterEqual(returned, 0)
		self._assert_pay(voucher, GROSS, [])

	def test_draft_positive_liquidation_does_not_reduce_another_employees_pay(self):
		_save_cash_advance("CA-DRAFT-POS", EMP_VICTIM, docstatus=0, amount=5000)
		voucher = _run_voucher(EMP_VICTIM)
		self._assert_pay(voucher, GROSS, [])

	def test_cancelled_liquidation_does_not_change_net_pay(self):
		_save_cash_advance("CA-CANCELLED", EMP_SELF, docstatus=2, amount=200)
		voucher = _run_voucher(EMP_SELF)
		self._assert_pay(voucher, GROSS, [])

	def test_submitted_negative_liquidation_does_not_increase_net_pay(self):
		_save_cash_advance("CA-SUBMITTED-NEG", EMP_SELF, docstatus=1, amount=-5000)
		voucher = _run_voucher(EMP_SELF)
		self._assert_pay(voucher, GROSS, [])

	def test_draft_does_not_offset_a_submitted_deduction(self):
		_save_cash_advance("CA-OK", EMP_SELF, docstatus=1, amount=200)
		_save_cash_advance("CA-DRAFT-NEG", EMP_SELF, docstatus=0, amount=-5000)
		voucher = _run_voucher(EMP_SELF)
		self._assert_pay(voucher, GROSS - 200, ["CA-OK"])

	def test_hrms_earnings_ignore_draft_and_negative_liquidations(self):
		_save_cash_advance("CA-OK", EMP_SELF, docstatus=1, amount=200)
		_save_cash_advance("CA-DRAFT-NEG", EMP_SELF, docstatus=0, amount=-5000)
		_save_cash_advance("CA-CANCELLED", EMP_SELF, docstatus=2, amount=300)
		totals = compute_period_pay(EMP_SELF, PAY_DATE, PAY_DATE, branch=BRANCH)
		self.assertEqual(_payroll_errors(), [])
		self.assertAlmostEqual(_flt(totals.total_basic_pay), GROSS)
		self.assertAlmostEqual(_flt(totals.less_cash_advance), 200)

	def test_negative_liquidation_is_rejected_on_cash_advance_validate(self):
		doc = CashAdvance()
		doc.employee = EMP_SELF
		doc.type = "Cash Advance"
		doc.liquidations = [Row(date=PAY_DATE, amount=-5000)]
		with self.assertRaises(Exception):
			doc.validate()

	def test_employee_self_service_can_create_draft_without_submit(self):
		"""DocPerm rows: create/write without if_owner, and no submit bit."""
		meta = json.loads(
			Path(__file__).resolve().parents[1].joinpath("cash_advance", "cash_advance.json").read_text()
		)
		ess = [perm for perm in meta["permissions"] if perm.get("role") == "Employee Self Service"]
		self.assertEqual(len(ess), 1)
		self.assertEqual(ess[0].get("create"), 1)
		self.assertEqual(ess[0].get("write"), 1)
		self.assertFalse(ess[0].get("submit"))
		self.assertFalse(ess[0].get("if_owner"))
		self.assertEqual(meta.get("is_submittable"), 1)


if __name__ == "__main__":
	unittest.main()
