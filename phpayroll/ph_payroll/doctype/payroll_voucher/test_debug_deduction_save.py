# Copyright (c) 2026, Agilasoft Technologies Inc. and contributors
# For license information, please see license.txt

"""Unauthorized draft payroll-voucher deduction writes.

These tests call the real ``test_populate_deductions`` method through the
whitelisted HTTP gate. They fail while that method can clear or replace
deduction rows on a draft voucher for a signed-in user who cannot write
Payroll Voucher, and they pass once that write is refused or the method is
no longer exposed.

The Frappe 16.65.0 steps below are implemented from the framework source
(tag v16.65.0), because this app declares ``frappe>=16,<17`` and does not
pin a site in this tree:

- ``frappe/__init__.py`` whitelist / is_whitelisted / call
- ``frappe/handler.py`` execute_cmd
- ``frappe/model/document.py`` get_doc_permission_check, _save,
  check_docstatus_transition, _validate_update_after_submit
- ``frappe/database/database.py`` get_list and fetch_as_dict
- ``frappe/model/qb_query.py`` DatabaseQuery.execute
- ``frappe/database/query.py`` check_select_permission
- ``frappe/permissions.py`` has_permission (select implied by read) and
  has_child_permission (child query without a parent doctype is denied)

Sibling whitelisted functions in payroll_voucher.py that do not share this
write are not covered here: ``test_fetch_cash_advance_with_deductions``
never saves, and ``test_specific_cash_advance``,
``debug_cash_advance_liquidations``, ``test_cash_advance_data``, and
``get_cash_advance_summary`` only read.
"""

from __future__ import unicode_literals

import copy
import datetime
import inspect
import sys
import types
import unittest


PAYROLL_VOUCHER_WRITE_ROLES = frozenset({
	"System Manager",
	"HR User",
	"Payroll Staff",
	"Payroll Supervisor",
	"Payroll Manager",
})
CASH_ADVANCE_READ_ROLES = frozenset({
	"System Manager",
	"Employee Self Service",
	"Payroll Staff",
})
CHILD_TABLES = frozenset({"Cash Advance Liquidation"})

# Payroll Voucher.deductions has no allow_on_submit (payroll_voucher.json).
DEDUCTIONS_ALLOW_ON_SUBMIT = False


class Flags:
	def __init__(self):
		self._values = {}

	def get(self, key, default=None):
		return self._values.get(key, default)

	def __setattr__(self, key, value):
		if key == "_values":
			object.__setattr__(self, key, value)
		else:
			self._values[key] = value

	def __getattr__(self, key):
		if key == "_values":
			raise AttributeError(key)
		return self._values.get(key)


class PermissionError(Exception):
	pass


class UpdateAfterSubmitError(Exception):
	pass


class ValidationError(Exception):
	pass


class ChildRow:
	def __init__(self, values):
		self.parentfield = "deductions"
		self.doctype = "Payroll Voucher Deductions"
		for key, value in values.items():
			setattr(self, key, value)

	def is_new(self):
		return not getattr(self, "name", None)

	def as_dict(self):
		return {
			"name": getattr(self, "name", None),
			"reference_no": getattr(self, "reference_no", None),
			"date": getattr(self, "date", None),
			"type": getattr(self, "type", None),
			"amount": getattr(self, "amount", None),
			"remarks": getattr(self, "remarks", None),
		}


class AttrDict(dict):
	"""frappe._dict shape returned by DatabaseQuery as_dict rows."""

	def __getattr__(self, key):
		try:
			return self[key]
		except KeyError as exc:
			raise AttributeError(key) from exc


def _install_frappe():
	"""Install the v16.65.0 behaviors this attack crosses. Real frappe wins if present."""
	if "frappe" in sys.modules and hasattr(sys.modules["frappe"], "__file__"):
		return sys.modules["frappe"]

	frappe = types.ModuleType("frappe")
	frappe.__file__ = None
	model = types.ModuleType("frappe.model")
	document_mod = types.ModuleType("frappe.model.document")
	utils_mod = types.ModuleType("frappe.utils")
	defaults_mod = types.ModuleType("frappe.defaults")

	frappe.model = model
	model.document = document_mod
	frappe.utils = utils_mod
	frappe.defaults = defaults_mod
	sys.modules["frappe"] = frappe
	sys.modules["frappe.model"] = model
	sys.modules["frappe.model.document"] = document_mod
	sys.modules["frappe.utils"] = utils_mod
	sys.modules["frappe.defaults"] = defaults_mod

	whitelisted = set()
	guest_methods = set()
	users = {}
	vouchers = {}
	cash_advances = []
	liquidations = []
	permission_checks = []

	def whitelist(allow_guest=False, xss_safe=False, methods=None):
		# frappe/__init__.py whitelist(): registers the function, guest only if asked.
		def inner(fn):
			whitelisted.add(fn)
			fn._phpayroll_allow_guest = bool(allow_guest)
			if allow_guest:
				guest_methods.add(fn)
			return fn

		return inner

	def _(message):
		return message

	def msgprint(*args, **kwargs):
		return None

	def throw(message, exc=None, title=None, **kwargs):
		if exc is None:
			exc = ValidationError
		raise exc(message)

	def getdate(value):
		if isinstance(value, datetime.datetime):
			return value.date()
		if isinstance(value, datetime.date):
			return value
		return datetime.date.fromisoformat(str(value)[:10])

	def flt(value, precision=None):
		try:
			number = float(value or 0)
		except (TypeError, ValueError):
			number = 0.0
		if precision is None:
			return number
		return round(number, precision)

	def cint(value):
		try:
			return int(value or 0)
		except (TypeError, ValueError):
			return 0

	def get_roles(user=None):
		user = user or frappe.session.user
		return list(users.get(user, []))

	def has_permission(doctype, ptype="read", doc=None, user=None, **kwargs):
		# frappe/permissions.py has_permission + has_child_permission.
		user = user or frappe.session.user
		permission_checks.append({
			"doctype": doctype,
			"ptype": ptype,
			"doc": getattr(doc, "name", doc),
			"user": user,
		})
		if user == "Administrator":
			return True
		if doctype in CHILD_TABLES and not kwargs.get("parent_doctype"):
			return False
		roles = set(users.get(user, []))
		if doctype == "Payroll Voucher":
			if ptype in ("read", "write", "create", "delete", "submit", "select", "print", "email", "report", "export", "share"):
				return bool(roles & PAYROLL_VOUCHER_WRITE_ROLES)
			return False
		if doctype == "Cash Advance":
			if ptype in ("read", "write", "create", "delete", "select", "print", "email", "report", "export", "share"):
				return bool(roles & CASH_ADVANCE_READ_ROLES)
			return False
		return False

	def get_list(doctype, *args, **kwargs):
		# frappe.db.get_list -> get_list -> DatabaseQuery.execute(ignore_permissions=False)
		# -> Engine.check_select_permission, which throws PermissionError.
		ignore_permissions = kwargs.get("ignore_permissions", False)
		filters = kwargs.get("filters") or {}
		if args and isinstance(args[0], dict) and not filters:
			filters = args[0]
		if not ignore_permissions and not has_permission(doctype, "select"):
			throw(
				"Insufficient Permission for {0}".format(doctype),
				PermissionError,
				title="Permission Error",
			)
		rows = []
		if doctype == "Cash Advance":
			for row in cash_advances:
				if filters.get("employee") and row["employee"] != filters["employee"]:
					continue
				if "docstatus" in filters and row["docstatus"] != filters["docstatus"]:
					continue
				rows.append(AttrDict(row))
		elif doctype == "Cash Advance Liquidation":
			for row in liquidations:
				if filters.get("parent") and row["parent"] != filters["parent"]:
					continue
				rows.append(AttrDict(row))
		return rows

	def exists(doctype, name=None):
		# Open period: the DocType exists and no closed row overlaps the voucher.
		if doctype == "DocType" and name == "Payroll Period":
			return True
		return False

	def sql(query, values=None, *args, **kwargs):
		return []

	def get_value(doctype, name, fieldname=None, *args, **kwargs):
		if doctype == "Employee":
			return "Employer A"
		return None

	class Document:
		def __init__(self, *args, **kwargs):
			self.flags = Flags()
			self.doctype = None
			self.name = None
			self.docstatus = 0
			self.deductions = []
			if args and isinstance(args[0], str):
				self.doctype = args[0]
				if len(args) > 1 and args[1] is not None:
					self.name = args[1]
					self.load_from_db()

		def load_from_db(self):
			# document.py load_from_db reads the row with SQL and does not check permission.
			stored = vouchers.get(self.name)
			if not stored:
				throw(
					"{0} {1} not found".format(self.doctype, self.name),
					ValidationError,
				)
			for key, value in stored.items():
				if key == "deductions":
					self.deductions = [ChildRow(copy.deepcopy(row)) for row in value]
				else:
					setattr(self, key, copy.deepcopy(value))

		def get(self, key, default=None):
			return getattr(self, key, default)

		def set(self, key, value):
			setattr(self, key, value)

		def append(self, key, values=None):
			row = ChildRow(values or {})
			getattr(self, key).append(row)
			return row

		def is_new(self):
			return bool(getattr(self, "__islocal", False))

		def has_permission(self, permtype="read", **kwargs):
			# document.py has_permission: ignore_permissions skips the role check.
			if self.flags.ignore_permissions:
				return True
			return has_permission(self.doctype, permtype, doc=self)

		def check_permission(self, permtype="read", permlevel=None):
			if not self.has_permission(permtype):
				throw(
					"You need the '{0}' permission on {1} {2}".format(permtype, self.doctype, self.name),
					PermissionError,
				)

		def save(self, ignore_permissions=None, ignore_version=None):
			# document.py _save order that decides whether the write lands.
			if ignore_permissions is not None:
				self.flags.ignore_permissions = ignore_permissions
			if self.get("__islocal") or not self.get("name"):
				throw("insert is not part of this attack", ValidationError)

			self.check_permission("write")

			previous = vouchers[self.name]
			previous_status = int(previous.get("docstatus") or 0)
			current_status = int(self.docstatus or 0)
			if previous_status == 0 and current_status == 0:
				self._action = "save"
			elif previous_status == 1 and current_status == 1:
				self._action = "update_after_submit"
				self.check_permission("submit")
			else:
				throw("Invalid docstatus transition", ValidationError)

			if self._action == "save":
				self.validate()
				# hooks.py doc_events Payroll Voucher validate -> enforce_freeze
				from phpayroll.ph_payroll.doctype.payroll_voucher.payroll_voucher import (
					enforce_freeze,
				)

				enforce_freeze(self)
			elif self._action == "update_after_submit":
				if not DEDUCTIONS_ALLOW_ON_SUBMIT and len(self.deductions) != len(previous["deductions"]):
					throw(
						"Not allowed to change Deductions after submission",
						UpdateAfterSubmitError,
					)
				before_refs = [row["reference_no"] for row in previous["deductions"]]
				after_refs = [getattr(row, "reference_no", None) for row in self.deductions]
				if before_refs != after_refs:
					throw(
						"Not allowed to change Deductions after submission",
						UpdateAfterSubmitError,
					)

			previous["deductions"] = [row.as_dict() for row in self.deductions]
			previous["net_pay"] = self.net_pay
			previous["docstatus"] = current_status
			return self

	def get_doc(doctype, name=None, **kwargs):
		# get_doc_str then get_doc_permission_check: check only when check_permission is set.
		from phpayroll.ph_payroll.doctype.payroll_voucher.payroll_voucher import (
			PayrollVoucher,
		)

		if doctype != "Payroll Voucher":
			throw("unexpected doctype {0}".format(doctype), ValidationError)
		doc = PayrollVoucher(doctype, name)
		check_permission = kwargs.get("check_permission")
		if check_permission:
			doc.check_permission(check_permission if isinstance(check_permission, str) else "read")
		return doc

	def call(fn, *args, **kwargs):
		# frappe.call drops kwargs the function does not accept, including ignore_permissions.
		parameters = inspect.signature(fn).parameters
		accepts_kwargs = any(
			parameter.kind == inspect.Parameter.VAR_KEYWORD for parameter in parameters.values()
		)
		newargs = dict(kwargs) if accepts_kwargs else {
			key: value for key, value in kwargs.items() if key in parameters
		}
		newargs.pop("ignore_permissions", None)
		newargs.pop("flags", None)
		return fn(*args, **newargs)

	def is_whitelisted(method):
		# frappe/__init__.py is_whitelisted, invoked from handler.execute_cmd.
		is_guest = frappe.session.user == "Guest"
		if method not in whitelisted or (is_guest and method not in guest_methods):
			throw(
				"You are not permitted to access this resource. Login to access",
				PermissionError,
				title="Method Not Allowed",
			)

	def invoke_api(user, voucher_name):
		"""handler.execute_cmd for /api/method/...test_populate_deductions."""
		frappe.session.user = user
		from phpayroll.ph_payroll.doctype.payroll_voucher import payroll_voucher as module

		method = getattr(module, "test_populate_deductions", None)
		if method is None:
			throw(
				"You are not permitted to access this resource. Login to access",
				PermissionError,
				title="Method Not Allowed",
			)
		is_whitelisted(method)
		form = {
			"cmd": "phpayroll.ph_payroll.doctype.payroll_voucher.payroll_voucher.test_populate_deductions",
			"voucher_name": voucher_name,
		}
		return call(method, **form)

	utils_mod.getdate = getdate
	utils_mod.flt = flt
	utils_mod.cint = cint
	utils_mod.add_days = lambda value, days: value
	utils_mod.get_datetime = lambda value=None: value
	utils_mod.time_diff_in_hours = lambda start, end: 0
	utils_mod.now_datetime = lambda: datetime.datetime(2026, 6, 15, 0, 0, 0)
	defaults_mod.get_user_default = lambda key=None: None

	document_mod.Document = Document
	frappe.whitelist = whitelist
	frappe._ = _
	frappe.msgprint = msgprint
	frappe.throw = throw
	frappe.get_doc = get_doc
	frappe.has_permission = has_permission
	frappe.get_roles = get_roles
	frappe.call = call
	frappe.PermissionError = PermissionError
	frappe.UpdateAfterSubmitError = UpdateAfterSubmitError
	frappe.ValidationError = ValidationError
	frappe.session = types.SimpleNamespace(user="Guest")
	frappe.flags = Flags()
	frappe.db = types.SimpleNamespace(
		get_list=get_list,
		exists=exists,
		sql=sql,
		get_value=get_value,
	)
	frappe._harness = types.SimpleNamespace(
		users=users,
		vouchers=vouchers,
		cash_advances=cash_advances,
		liquidations=liquidations,
		permission_checks=permission_checks,
		whitelisted=whitelisted,
		guest_methods=guest_methods,
		invoke_api=invoke_api,
	)
	return frappe


frappe = _install_frappe()

from phpayroll.ph_payroll.doctype.payroll_voucher.payroll_voucher import (  # noqa: E402
	test_populate_deductions,
)


KEPT_REFERENCE = "CA-KEEP"
VOUCHER_NAME = "HR-EMP-00072-2026-06-30-Regular"
NET_PAY = 18450.25


def _seed(docstatus):
	frappe._harness.permission_checks[:] = []
	frappe._harness.cash_advances[:] = [
		{
			"name": "CA-OTHER",
			"employee": "HR-EMP-00072",
			"docstatus": 1,
			"date": "2026-06-02",
			"type": "Cash Advance",
			"purpose": "Travel",
			"amount": 900,
		}
	]
	frappe._harness.liquidations[:] = [
		{"parent": "CA-OTHER", "date": "2026-06-10", "amount": 900}
	]
	frappe._harness.vouchers[VOUCHER_NAME] = {
		"name": VOUCHER_NAME,
		"doctype": "Payroll Voucher",
		"employee": "HR-EMP-00072",
		"date_from": "2026-06-01",
		"date_to": "2026-06-30",
		"branch": "Main",
		"run_type": "Regular",
		"docstatus": docstatus,
		"net_pay": NET_PAY,
		"deductions": [
			{
				"name": "DED-1",
				"reference_no": KEPT_REFERENCE,
				"date": "2026-06-12",
				"type": "Cash Advance",
				"amount": 500,
				"remarks": "Recovered from pay",
			}
		],
	}
	frappe._harness.users.clear()
	frappe._harness.users["ess@example.com"] = ["Employee Self Service"]
	frappe._harness.users["clerk@example.com"] = []
	frappe._harness.users["Guest"] = []


def _stored():
	return frappe._harness.vouchers[VOUCHER_NAME]


def _references():
	return [row["reference_no"] for row in _stored()["deductions"]]


class TestDebugDeductionSave(unittest.TestCase):
	def _call(self, user, docstatus=0):
		_seed(docstatus)
		try:
			result = frappe._harness.invoke_api(user, VOUCHER_NAME)
		except frappe.PermissionError as exc:
			result = {"success": False, "error": str(exc)}
		return result

	def _assert_recovery_record_unchanged(self, result):
		self.assertEqual(
			_references(),
			[KEPT_REFERENCE],
			"draft cash-advance recovery lines changed: result={0}".format(result),
		)
		self.assertEqual(_stored()["net_pay"], NET_PAY)
		self.assertEqual(_stored()["deductions"][0]["amount"], 500)
		self.assertFalse(result.get("success"))

	def test_employee_self_service_cannot_clear_draft_deduction_lines(self):
		# ESS can read Cash Advance and cannot write Payroll Voucher.
		result = self._call("ess@example.com", docstatus=0)
		self._assert_recovery_record_unchanged(result)

	def test_signed_in_user_without_payroll_role_cannot_clear_draft_deduction_lines(self):
		# No Cash Advance read: the replacement lookup cannot see recovery rows.
		result = self._call("clerk@example.com", docstatus=0)
		self._assert_recovery_record_unchanged(result)

	def test_guest_cannot_call_the_method(self):
		result = self._call("Guest", docstatus=0)
		self._assert_recovery_record_unchanged(result)

	def test_submitted_voucher_deduction_lines_stay(self):
		result = self._call("ess@example.com", docstatus=1)
		self._assert_recovery_record_unchanged(result)

	def test_permission_check_must_bind_the_voucher_that_is_saved(self):
		"""A write grant for another voucher must not authorize this draft."""
		_seed(0)
		frappe._harness.users["ess@example.com"] = ["Employee Self Service"]
		original_has_permission = frappe.has_permission

		def has_permission(doctype, ptype="read", doc=None, user=None, **kwargs):
			checked_name = getattr(doc, "name", doc)
			if (
				doctype == "Payroll Voucher"
				and ptype == "write"
				and checked_name == "OTHER-VOUCHER"
			):
				return True
			return original_has_permission(doctype, ptype, doc=doc, user=user, **kwargs)

		frappe.has_permission = has_permission
		try:
			try:
				result = frappe._harness.invoke_api("ess@example.com", VOUCHER_NAME)
			except frappe.PermissionError as exc:
				result = {"success": False, "error": str(exc)}
		finally:
			frappe.has_permission = original_has_permission
		self._assert_recovery_record_unchanged(result)


if __name__ == "__main__":
	unittest.main()
