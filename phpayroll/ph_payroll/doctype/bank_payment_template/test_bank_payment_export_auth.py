# Copyright (c) 2026, Agilasoft Technologies Inc. and contributors
# For license information, please see license.txt

"""Authorization tests for the bank payroll export download.

These tests call the real ``export_payroll_bank_file`` through the same
steps Frappe 16.65.0 uses for ``GET /api/method/<dotted.path>``:

- ``frappe.api.v1.handle_rpc_call`` sets ``form_dict.cmd`` and calls
  ``frappe.handler.handle`` (``frappe/api/v1.py``).
- ``execute_cmd`` checks ``is_whitelisted`` and ``is_valid_http_method``,
  then ``frappe.call`` (``frappe/handler.py``). Guest is rejected there.
  A signed-in user is not.
- ``get_doc`` loads the named row and runs ``check_permission`` only when
  ``check_permission`` is passed (``frappe/model/document.py``). This
  export does not pass it. ``db.exists`` does not check permission.
- The response type ``download`` sends ``filecontent`` as the body
  (``frappe/utils/response.py`` ``as_raw``).

The permission oracle is the DocType JSON in this app, evaluated the way
``get_role_permissions`` / ``has_user_permission`` do: role rows grant
doctype access, and a user-permission list for a DocType limits which
names that user may read. ``Desk User``, ``All``, and ``Guest`` are the
roles Frappe adds for a System User and do not appear on these DocTypes.

The tests fail while a signed-in user without read permission can download
net pay, tax, and taxable income. They pass once Guest is rejected and
each exported Bank Payment Template and Payroll Voucher is the same
document that was authorized for read.
"""

from __future__ import unicode_literals

import importlib
import inspect
import json
import os
import sys
import types
import unittest
from pathlib import Path


METHOD = (
	"phpayroll.ph_payroll.doctype.bank_payment_template."
	"bank_payment_template.export_payroll_bank_file"
)
HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[4]
VOUCHER_JSON = HERE.parent / "payroll_voucher" / "payroll_voucher.json"
TEMPLATE_JSON = HERE / "bank_payment_template.json"

TEMPLATE = "BDO"
ALLOWED_VOUCHER = "HR-EMP-00001-2026-06-30-Regular"
OTHER_VOUCHER = "HR-EMP-00002-2026-06-30-Regular"
ALLOWED_NET = "48250.75"
ALLOWED_TAXABLE = "51000.5"
ALLOWED_TAX = "3500.25"
OTHER_NET = "99999.01"
OTHER_TAXABLE = "77777.03"
OTHER_TAX = "8888.02"
HIDDEN_ACCOUNT = "SECRET-ACCT"
DESK_USER = "desk-user@example.com"
PAYROLL_READER = "payroll-reader@example.com"


def _flt(value, precision=None):
	"""Match ``frappe.utils.data.flt`` for the values this export formats."""
	if value is None:
		return 0.0
	if isinstance(value, str):
		value = value.replace(",", "")
	try:
		return float(value)
	except (TypeError, ValueError):
		return 0.0


class _Session(dict):
	def __getattr__(self, key):
		try:
			return self[key]
		except KeyError:
			raise AttributeError(key)

	def __setattr__(self, key, value):
		self[key] = value


class _LoadedDoc(object):
	def __init__(self, data):
		self.__dict__.update(data)
		self.flags = types.SimpleNamespace(ignore_permissions=False)

	def get(self, key, default=None):
		return self.__dict__.get(key, default)

	def has_permission(self, permtype="read", user=None):
		if self.flags.ignore_permissions:
			return True
		return has_permission(self.doctype, permtype, self, user=user)

	def check_permission(self, permtype="read"):
		if not self.has_permission(permtype):
			throw("Not permitted", PermissionError)


class _DB(object):
	def __init__(self):
		self.rows = {}

	def add(self, doctype, name, **fields):
		self.rows[(doctype, name)] = {"doctype": doctype, "name": name, **fields}

	def exists(self, dt, dn=None, cache=False, debug=False):
		# frappe.database.database.Database.exists -> get_value(..., ignore=True).
		# That read does not consult has_permission.
		if (dt, dn) in self.rows:
			return dn
		return None

	def snapshot(self, doctype, name):
		row = self.rows.get((doctype, name))
		if row is None:
			raise DoesNotExistError("{0} {1} not found".format(doctype, name))
		return dict(row)


class PermissionError(Exception):
	pass


class DoesNotExistError(Exception):
	pass


class ValidationError(Exception):
	pass


whitelisted = set()
guest_methods = set()
allowed_http_methods = {}
db = _DB()
session = _Session(user="Guest")
response = {}
local = types.SimpleNamespace(request=types.SimpleNamespace(method="GET"))
# User Permission rows. Empty means the role grant is enough, matching
# has_user_permission when get_user_permissions() is empty.
user_permissions = {}
# Applied only when has_permission resolves a document by name. A later
# get_doc of that name then sees the replacement. A check on the already
# loaded document object does not.
name_check_swap = {}
roles_for_user = {}
doctype_perms = {}


def _(message, context=None):
	return message


def throw(msg, exc=ValidationError, title=None, **kwargs):
	if isinstance(exc, type) and issubclass(exc, Exception):
		raise exc(msg)
	raise exc


def whitelist(allow_guest=False, xss_safe=False, methods=None):
	"""Same registration contract as ``frappe.whitelist`` in v16.65.0."""
	if not methods:
		methods = ("GET", "POST", "PUT", "DELETE", "QUERY")
	elif isinstance(methods, str):
		methods = (methods,)
	else:
		methods = tuple(methods)
	if "GET" in methods and "QUERY" not in methods:
		methods = (*methods, "QUERY")

	def innerfn(fn):
		import functools

		@functools.wraps(fn)
		def wrapper(*args, **kwargs):
			# export_payroll_bank_file has no annotations, so
			# validate_argument_types leaves the arguments unchanged.
			return fn(*args, **kwargs)

		whitelisted.add(wrapper)
		allowed_http_methods[wrapper] = methods
		if allow_guest:
			guest_methods.add(wrapper)
		return wrapper

	return innerfn


def is_whitelisted(method):
	is_guest = session["user"] == "Guest"
	if method not in whitelisted or (is_guest and method not in guest_methods):
		throw("You are not permitted to access this resource.", PermissionError)


def is_valid_http_method(method):
	if local.request.method not in allowed_http_methods[method]:
		throw("Method not allowed", PermissionError)


def get_newargs(fn, kwargs):
	signature = inspect.signature(fn)
	variable_kwargs = any(
		parameter.kind == inspect.Parameter.VAR_KEYWORD
		for parameter in signature.parameters.values()
	)
	if variable_kwargs:
		newargs = dict(kwargs)
	else:
		newargs = {key: value for key, value in kwargs.items() if key in signature.parameters}
	newargs.pop("ignore_permissions", None)
	newargs.pop("flags", None)
	return newargs


def call(fn, *args, **kwargs):
	return fn(*args, **get_newargs(fn, kwargs))


def _role_allows(user, doctype, ptype):
	if user == "Administrator":
		return True
	roles = set(roles_for_user.get(user) or [])
	for perm in doctype_perms.get(doctype) or []:
		if perm.get("role") not in roles:
			continue
		if int(perm.get("permlevel") or 0) != 0:
			continue
		if int(perm.get(ptype) or 0):
			return True
	return False


def _user_perm_allows(user, doctype, name):
	rules = (user_permissions.get(user) or {}).get(doctype)
	if not rules:
		return True
	return str(name) in rules


def has_permission(doctype, ptype="read", doc=None, user=None, **kwargs):
	"""Role grant plus optional user-permission name list.

	Mirrors the decision in ``frappe.permissions.has_permission`` /
	``get_doc_permissions`` / ``has_user_permission`` for these DocTypes:
	no if-owner rows, no controller hook, no share rows in this test.
	"""
	user = user or session["user"]
	if user == "Administrator":
		return True
	if user == "Guest":
		return False

	target_name = None
	if isinstance(doc, str):
		target_name = doc
	elif doc is not None:
		doctype = getattr(doc, "doctype", doctype)
		target_name = getattr(doc, "name", None)

	if target_name is None:
		return _role_allows(user, doctype, ptype)

	allowed = _role_allows(user, doctype, ptype) and _user_perm_allows(user, doctype, target_name)
	if isinstance(doc, str) and allowed:
		overlay = name_check_swap.get((doctype, target_name))
		if overlay:
			db.rows[(doctype, target_name)].update(overlay)
	return allowed


def get_doc(*args, **kwargs):
	"""Load a stored row. Permission runs only when asked, as in v16.65.0."""
	if not args or not isinstance(args[0], str):
		raise ValueError("expected doctype name")
	doctype = args[0]
	name = args[1] if len(args) > 1 else None
	doc = _LoadedDoc(db.snapshot(doctype, name))
	check = kwargs.get("check_permission")
	if check:
		doc.check_permission(check if isinstance(check, str) else "read")
	return doc


def _install_frappe_stub():
	frappe_mod = types.ModuleType("frappe")
	frappe_mod.whitelist = whitelist
	frappe_mod.get_doc = get_doc
	frappe_mod.has_permission = has_permission
	frappe_mod.throw = throw
	frappe_mod._ = _
	frappe_mod.session = session
	frappe_mod.response = response
	frappe_mod.local = local
	frappe_mod.db = db
	frappe_mod.PermissionError = PermissionError
	frappe_mod.DoesNotExistError = DoesNotExistError
	frappe_mod.ValidationError = ValidationError
	frappe_mod.whitelisted = whitelisted
	frappe_mod.guest_methods = guest_methods

	utils_mod = types.ModuleType("frappe.utils")
	utils_mod.flt = _flt
	model_mod = types.ModuleType("frappe.model")
	document_mod = types.ModuleType("frappe.model.document")

	class Document(object):
		def __init__(self, *args, **kwargs):
			self.flags = types.SimpleNamespace()

	document_mod.Document = Document
	model_mod.document = document_mod

	sys.modules["frappe"] = frappe_mod
	sys.modules["frappe.utils"] = utils_mod
	sys.modules["frappe.model"] = model_mod
	sys.modules["frappe.model.document"] = document_mod
	return frappe_mod


def _load_export():
	if str(REPO_ROOT) not in sys.path:
		sys.path.insert(0, str(REPO_ROOT))
	frappe_mod = _install_frappe_stub()
	name = "phpayroll.ph_payroll.doctype.bank_payment_template.bank_payment_template"
	sys.modules.pop(name, None)
	module = importlib.import_module(name)
	# The function closes over the frappe module object it imported.
	# Keep that object's response/session/db as the ones the tests mutate.
	module.frappe.response = frappe_mod.response
	module.frappe.session = frappe_mod.session
	module.frappe.db = frappe_mod.db
	module.frappe.local = frappe_mod.local
	return module


def _load_doctype_perms():
	doctype_perms["Bank Payment Template"] = json.loads(TEMPLATE_JSON.read_text())["permissions"]
	doctype_perms["Payroll Voucher"] = json.loads(VOUCHER_JSON.read_text())["permissions"]


def _reset_world():
	db.rows.clear()
	user_permissions.clear()
	name_check_swap.clear()
	roles_for_user.clear()
	response.clear()
	session["user"] = "Guest"
	local.request.method = "GET"
	# Automatic roles from frappe.permissions.get_roles for a System User.
	roles_for_user[DESK_USER] = ["All", "Guest", "Desk User"]
	roles_for_user[PAYROLL_READER] = ["All", "Guest", "Desk User", "System Manager"]


def _seed_payroll():
	db.add(
		"Bank Payment Template",
		TEMPLATE,
		column_map=json.dumps(
			["employee_name", "net_pay", "taxable_income", "tax", "bank_account"]
		),
		delimiter=",",
		include_header=1,
	)
	db.add(
		"Payroll Voucher",
		ALLOWED_VOUCHER,
		employee="HR-EMP-00001",
		employee_name="Ana Cruz",
		branch="Branch A",
		net_pay=48250.75,
		taxable_income=51000.5,
		tax=3500.25,
		date_to="2026-06-30",
		run_type="Regular",
		bank_account=HIDDEN_ACCOUNT,
	)
	db.add(
		"Payroll Voucher",
		OTHER_VOUCHER,
		employee="HR-EMP-00002",
		employee_name="Ben Santos",
		branch="Branch A",
		net_pay=99999.01,
		taxable_income=77777.03,
		tax=8888.02,
		date_to="2026-06-30",
		run_type="Regular",
		bank_account=HIDDEN_ACCOUNT,
	)


def _download_body():
	"""What ``as_raw`` puts on the HTTP response once type is ``download``."""
	if response.get("type") != "download":
		return response.get("filecontent") or ""
	return response.get("filecontent") or ""


def invoke(user, voucher_names, template_code=TEMPLATE, http_method="GET"):
	"""Run the whitelisted method the way ``execute_cmd`` does.

	``hooks.py`` does not set ``override_whitelisted_methods``, so the
	dotted path is not replaced. GET is in the default whitelist method
	list and is not a CSRF-protected method.
	"""
	session["user"] = user
	response.clear()
	if not isinstance(voucher_names, str):
		voucher_names = json.dumps(voucher_names)
	form = {
		"cmd": METHOD,
		"template_code": template_code,
		"voucher_names": voucher_names,
	}
	local.request.method = http_method
	method = export_module.export_payroll_bank_file
	is_whitelisted(method)
	is_valid_http_method(method)
	call(method, **form)
	return _download_body()


export_module = _load_export()
_load_doctype_perms()


class TestBankPayrollExportAuthorization(unittest.TestCase):
	def setUp(self):
		_reset_world()
		_seed_payroll()
		self._files_before = set(os.listdir(str(HERE)))

	def tearDown(self):
		self.assertEqual(
			self._files_before,
			set(os.listdir(str(HERE))),
			"export left a file behind in the bank payment template directory",
		)

	def test_guest_is_rejected_before_any_download(self):
		with self.assertRaises(PermissionError):
			invoke("Guest", [ALLOWED_VOUCHER])
		body = response.get("filecontent") or ""
		self.assertNotIn(ALLOWED_NET, body)
		self.assertNotIn(ALLOWED_TAX, body)
		self.assertNotIn(ALLOWED_TAXABLE, body)

	def test_desk_user_without_voucher_read_is_rejected(self):
		"""A System User's automatic roles are All, Guest, and Desk User.

		Those roles are not on Bank Payment Template or Payroll Voucher.
		The voucher name is the autoname format employee-date_to-run_type.
		"""
		rejected = False
		body = ""
		try:
			body = invoke(DESK_USER, [ALLOWED_VOUCHER, OTHER_VOUCHER])
		except PermissionError:
			rejected = True
			body = response.get("filecontent") or ""
		self.assertTrue(
			rejected,
			"desk user downloaded payroll compensation: {0!r}".format(body),
		)
		for leaked in (ALLOWED_NET, ALLOWED_TAX, ALLOWED_TAXABLE, OTHER_NET, OTHER_TAX, OTHER_TAXABLE, HIDDEN_ACCOUNT):
			self.assertNotIn(leaked, body)
		self.assertFalse(response.get("type") == "download" and ALLOWED_NET in (response.get("filecontent") or ""))

	def test_reader_cannot_download_a_voucher_they_cannot_read(self):
		"""System Manager may read both DocTypes. A user permission limits names.

		The file must not contain the other voucher. Skipping that name or
		refusing the call are both acceptable. Writing the file and then
		raising is not.
		"""
		user_permissions[PAYROLL_READER] = {"Payroll Voucher": {ALLOWED_VOUCHER}}
		try:
			body = invoke(PAYROLL_READER, [ALLOWED_VOUCHER, OTHER_VOUCHER])
		except PermissionError:
			body = response.get("filecontent") or ""
			self.assertNotIn(OTHER_NET, body)
			self.assertNotIn(OTHER_TAX, body)
			self.assertNotIn(OTHER_TAXABLE, body)
			self.assertNotIn(HIDDEN_ACCOUNT, body)
			return
		self.assertIn(ALLOWED_NET, body)
		self.assertIn(ALLOWED_TAX, body)
		self.assertIn(ALLOWED_TAXABLE, body)
		self.assertNotIn(OTHER_NET, body)
		self.assertNotIn(OTHER_TAX, body)
		self.assertNotIn(OTHER_TAXABLE, body)
		self.assertNotIn(HIDDEN_ACCOUNT, body)
		self.assertNotIn("Ben Santos", body)

	def test_name_relookup_cannot_swap_the_authorized_voucher(self):
		"""Permission checked by name, then the row loaded again, must not export the swap.

		``has_permission`` on a document name re-reads that name. If the
		export loads the voucher again after that check, it would format
		whatever row is stored then. The download has to be the row that
		was authorized, which is the one ``get_doc`` already holds when
		``check_permission`` runs on that object.
		"""
		user_permissions[PAYROLL_READER] = {"Payroll Voucher": {ALLOWED_VOUCHER}}
		name_check_swap[("Payroll Voucher", ALLOWED_VOUCHER)] = {
			"employee": "HR-EMP-00002",
			"employee_name": "Ben Santos",
			"net_pay": 99999.01,
			"taxable_income": 77777.03,
			"tax": 8888.02,
			"bank_account": HIDDEN_ACCOUNT,
		}
		body = invoke(PAYROLL_READER, [ALLOWED_VOUCHER])
		self.assertIn(ALLOWED_NET, body)
		self.assertIn(ALLOWED_TAX, body)
		self.assertIn(ALLOWED_TAXABLE, body)
		self.assertIn("Ana Cruz", body)
		self.assertNotIn(OTHER_NET, body)
		self.assertNotIn(OTHER_TAX, body)
		self.assertNotIn(OTHER_TAXABLE, body)
		self.assertNotIn("Ben Santos", body)
		self.assertNotIn(HIDDEN_ACCOUNT, body)

	def test_authorized_export_keeps_the_column_allowlist(self):
		body = invoke(PAYROLL_READER, json.dumps([ALLOWED_VOUCHER]))
		self.assertEqual(response.get("type"), "download")
		self.assertEqual(response.get("filename"), "BDO_payroll_export.csv")
		self.assertEqual(
			body,
			"\n".join(
				[
					"employee_name,net_pay,taxable_income,tax,bank_account",
					"Ana Cruz,{0},{1},{2},".format(ALLOWED_NET, ALLOWED_TAXABLE, ALLOWED_TAX),
				]
			),
		)
		self.assertNotIn(HIDDEN_ACCOUNT, body)

	def test_missing_voucher_adds_no_row(self):
		body = invoke(
			PAYROLL_READER,
			[ALLOWED_VOUCHER, "HR-EMP-00999-2026-06-30-Regular"],
		)
		self.assertIn(ALLOWED_NET, body)
		self.assertEqual(body.count("\n"), 1)
		self.assertNotIn("HR-EMP-00999", body)


if __name__ == "__main__":
	unittest.main()
