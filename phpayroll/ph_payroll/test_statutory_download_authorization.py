# Copyright (c) 2026, Agilasoft Technologies Inc. and contributors
# For license information, please see license.txt

"""Authorization tests for statutory form, text, and CSV downloads.

These tests fail while a signed-in user who is not allowed to open the
statutory reports can still download payroll totals and government IDs.
They pass once those downloads require the report roles and the employee
aggregate honors document permissions, including user permissions.

The Frappe stand-in below follows frappe 16.65.0 (the app requires
``frappe>=16,<17``): ``@frappe.whitelist()`` only requires a login,
``handler.execute_cmd`` calls the method after ``is_whitelisted``, and
``frappe.get_all`` forces ``ignore_permissions=True``. ``frappe.get_list``
and ``frappe.db.sql`` keep the permission behavior of that version.
"""

from __future__ import annotations

import datetime
import glob
import importlib
import inspect
import json
import os
import sys
import types
import unittest
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parents[2]
REPORT_JSON = {
	"BIR 1601-C": REPO_ROOT / "phpayroll/ph_payroll/report/bir_1601_c/bir_1601_c.json",
	"BIR 1604-C": REPO_ROOT / "phpayroll/ph_payroll/report/bir_1604_c/bir_1604_c.json",
	"SSS R-3": REPO_ROOT / "phpayroll/ph_payroll/report/sss_r_3/sss_r_3.json",
	"PhilHealth RF-1": REPO_ROOT / "phpayroll/ph_payroll/report/philhealth_rf_1/philhealth_rf_1.json",
	"Pag-IBIG MCRF": REPO_ROOT / "phpayroll/ph_payroll/report/pag_ibig_mcrf/pag_ibig_mcrf.json",
}

# Distinctive values seeded for two companies. Assertions look for these
# strings in download bodies, so a role check that still returns the other
# company's rows fails.
ACME_TIN = "111222333"
ACME_SSS = "1011111111"
ACME_PHIC = "121111111111"
ACME_HDMF = "111111111111"
ACME_MOBILE = "09170001111"
ACME_ADDRESS = "1 Acme Street"
ACME_DOB = datetime.date(1990, 1, 15)
ACME_DOB_FORM = "01151990"
ACME_TAX = 1111.11

OTHER_TIN = "999888777"
OTHER_SSS = "3499999999"
OTHER_PHIC = "999999999999"
OTHER_HDMF = "999999999999"
OTHER_MOBILE = "09179999999"
OTHER_ADDRESS = "99 Other Road"
OTHER_DOB = datetime.date(1985, 12, 31)
OTHER_DOB_FORM = "12311985"
OTHER_TAX = 4242.42

VOUCHER_ONLY_SSS = "7770007777"
VOUCHER_ONLY_TIN = "777666555"
VOUCHER_ONLY_TAX = 7777.77

OTHER_SECRETS = (
	OTHER_TIN,
	OTHER_SSS,
	OTHER_PHIC,
	OTHER_HDMF,
	OTHER_MOBILE,
	OTHER_ADDRESS,
	"99 OTHER ROAD",
	OTHER_DOB_FORM,
	"4242.42",
	VOUCHER_ONLY_SSS,
	VOUCHER_ONLY_TIN,
	"7777.77",
	"EMP-OTHER",
	"EMP-VOUCHER",
)

LINK_FIELDS = {
	"Employee": [{"fieldname": "company", "options": "Company"}],
	"Salary Slip": [
		{"fieldname": "company", "options": "Company"},
		{"fieldname": "employee", "options": "Employee"},
	],
	"Payroll Voucher": [{"fieldname": "employee", "options": "Employee"}],
}

# Read roles copied from the doctypes this app runs against:
# ERPNext version-16 Employee, HRMS version-16 Salary Slip, and this app's
# Payroll Voucher. Accounts User has select on Employee and no read.
# Payroll Staff can read vouchers and is not on the statutory report roles.
PERMISSIONS = {
	"Employee": [
		{"role": "Employee", "read": 1},
		{"role": "HR User", "read": 1},
		{"role": "HR Manager", "read": 1},
		{"role": "System Manager", "read": 1},
		{"role": "Accounts User", "select": 1},
	],
	"Salary Slip": [
		{"role": "HR User", "read": 1},
		{"role": "HR Manager", "read": 1},
		{"role": "Employee", "read": 1},
	],
	"Payroll Voucher": [
		{"role": "System Manager", "read": 1},
		{"role": "HR User", "read": 1},
		{"role": "Payroll Staff", "read": 1},
		{"role": "Payroll Supervisor", "read": 1},
		{"role": "Payroll Manager", "read": 1},
	],
	"Company": [
		{"role": "HR User", "read": 1},
		{"role": "HR Manager", "read": 1},
		{"role": "System Manager", "read": 1},
		{"role": "Employee", "read": 1},
		{"role": "Accounts User", "read": 1},
		{"role": "Payroll Staff", "read": 1},
	],
	"PH Payroll Settings": [
		{"role": "HR User", "read": 1},
		{"role": "HR Manager", "read": 1},
		{"role": "System Manager", "read": 1},
	],
}

KNOWN_DOCTYPES = {
	"Employee",
	"Salary Slip",
	"Payroll Voucher",
	"Company",
	"PH Payroll Settings",
	"File",
	"Has Role",
	"Report",
}


class _dict(dict):
	def __getattr__(self, key):
		try:
			return self[key]
		except KeyError as exc:
			raise AttributeError(key) from exc

	def __setattr__(self, key, value):
		self[key] = value


class PermissionError(Exception):
	http_status_code = 403


class ValidationError(Exception):
	http_status_code = 417


class AppNotInstalledError(Exception):
	pass


class Site:
	def __init__(self):
		self.users = {}
		self.rows = {
			"Employee": [],
			"Salary Slip": [],
			"Payroll Voucher": [],
			"Company": [],
			"PH Payroll Settings": [],
			"File": [],
			"Has Role": [],
		}
		self.saved_files = []
		self.deleted_docs = []
		self.queries = []
		self.whitelisted = set()
		self.guest_methods = set()
		self.response = _dict()
		self.session = _dict(user="Guest")
		self.report_roles = {}

	def reset_effects(self):
		self.saved_files = []
		self.deleted_docs = []
		self.queries = []
		self.response = _dict()
		self.rows["File"] = []


SITE = Site()


def _roles_for(user):
	if not user or user == "Guest":
		return ["Guest"]
	record = SITE.users.get(user) or {}
	# frappe.permissions.get_roles adds All and Guest for a logged-in user.
	return list(record.get("roles") or []) + ["All", "Guest"]


def _user_permissions(user):
	record = SITE.users.get(user) or {}
	out = {}
	for doctype, docs in (record.get("user_permissions") or {}).items():
		out[doctype] = [{"doc": doc, "applicable_for": None} for doc in docs]
	return out


def _has_role_perm(doctype, ptype, user):
	roles = set(_roles_for(user))
	for perm in PERMISSIONS.get(doctype, []):
		if perm["role"] not in roles:
			continue
		if ptype == "select" and (perm.get("select") or perm.get("read")):
			return True
		if ptype == "read" and perm.get("read"):
			return True
	return False


def _only_has_select(doctype, user):
	return _has_role_perm(doctype, "select", user) and not _has_role_perm(doctype, "read", user)


def _match(row, filters):
	if not filters:
		return True
	for key, cond in filters.items():
		value = row.get(key)
		if isinstance(cond, (list, tuple)):
			op, expected = cond[0], cond[1]
			if op == "in" and value not in set(expected):
				return False
			if op == "<=" and (value is None or value > expected):
				return False
			if op == ">=" and (value is None or value < expected):
				return False
			if op == "like":
				pattern = str(expected).replace("%", "")
				if pattern not in str(value or ""):
					return False
		elif value != cond:
			return False
	return True


def _restrict(doctype, rows, user):
	"""User-permission conditions from frappe 16.65.0 DatabaseQuery.

	Non-strict mode keeps rows whose link is empty or in the allowed docs.
	``ignore_permissions`` (frappe.get_all) does not call this.
	"""
	perms = _user_permissions(user)
	if not perms:
		return rows
	links = [{"fieldname": "name", "options": doctype}] + list(LINK_FIELDS.get(doctype, []))
	kept = []
	for row in rows:
		allowed = True
		for link in links:
			entries = perms.get(link["options"]) or []
			docs = [entry["doc"] for entry in entries if not entry.get("applicable_for")]
			if not docs:
				continue
			value = row.get(link["fieldname"])
			if value not in (None, "") and value not in docs:
				allowed = False
				break
		if allowed:
			kept.append(row)
	return kept


def _project(doctype, rows, fields, user, ignore_permissions):
	if ignore_permissions or not _only_has_select(doctype, user):
		return rows
	# Select permission exposes search fields, not government IDs or pay.
	allowed = {"name", "employee_name"}
	projected = []
	for row in rows:
		kept = _dict(row)
		for field in list(kept):
			if field not in allowed and field not in ("doctype",):
				if not fields or field in fields or fields == ["*"]:
					kept.pop(field, None)
		projected.append(kept)
	return projected


def get_list(doctype, *args, **kwargs):
	fields = kwargs.get("fields")
	filters = kwargs.get("filters")
	# frappe get_list swaps fields and filters when the caller passes them positionally
	# the way DatabaseQuery.execute does.
	if args:
		if isinstance(args[0], (dict, list)) and (not fields or isinstance(fields, str)):
			filters = args[0]
			if len(args) > 1:
				fields = args[1]
		else:
			fields = args[0]
			if len(args) > 1:
				filters = args[1]
	ignore_permissions = bool(kwargs.get("ignore_permissions"))
	user = kwargs.get("user") or SITE.session.user
	if not ignore_permissions and not (
		_has_role_perm(doctype, "select", user) or _has_role_perm(doctype, "read", user)
	):
		raise PermissionError(f"Insufficient Permission for {doctype}")
	rows = [row for row in SITE.rows.get(doctype, []) if _match(row, filters)]
	if not ignore_permissions:
		rows = _restrict(doctype, rows, user)
		rows = _project(doctype, rows, fields, user, ignore_permissions)
	pluck = kwargs.get("pluck")
	if pluck:
		return [row.get(pluck) for row in rows]
	return [_dict(row) for row in rows]


def get_all(doctype, *args, **kwargs):
	# frappe/__init__.py get_all: permissions are not checked.
	kwargs["ignore_permissions"] = True
	kwargs.setdefault("limit_page_length", 0)
	return get_list(doctype, *args, **kwargs)


def get_value(doctype, filters, fieldname="name", as_dict=False, **kwargs):
	# frappe.db.get_value does not check permissions.
	if isinstance(filters, str):
		matches = [row for row in SITE.rows.get(doctype, []) if row.get("name") == filters]
	elif isinstance(filters, dict):
		matches = [row for row in SITE.rows.get(doctype, []) if _match(row, filters)]
	else:
		matches = []
	if not matches:
		return {} if as_dict else None
	row = matches[0]
	if isinstance(fieldname, (list, tuple)):
		data = {field: row.get(field) for field in fieldname}
		return _dict(data) if as_dict else data
	if as_dict:
		return _dict({fieldname: row.get(fieldname)})
	return row.get(fieldname)


def db_exists(doctype, name=None):
	if doctype == "DocType":
		return name in KNOWN_DOCTYPES
	if name is None:
		return doctype in KNOWN_DOCTYPES
	return any(row.get("name") == name for row in SITE.rows.get(doctype, []))


def db_sql(query, params=None, as_dict=False, **kwargs):
	# frappe.db.sql applies no permission check. List parameters are honored
	# so a fix can restrict the query to employees get_list already allowed.
	SITE.queries.append(query)
	params = params or {}
	year = params.get("y")
	grouped = {}
	for voucher in SITE.rows["Payroll Voucher"]:
		if voucher.get("docstatus") != 1:
			continue
		if voucher.get("run_type") not in ("Regular", "Special"):
			continue
		if year is not None and voucher["date_to"].year != int(year):
			continue
		if params.get("branch") is not None and (voucher.get("branch") or "") != params.get("branch"):
			continue
		bucket = grouped.setdefault(
			voucher["employee"],
			_dict(
				employee=voucher["employee"],
				employee_name=voucher.get("employee_name"),
				registered_name=voucher.get("employee_name"),
				company=voucher.get("company"),
				total_basic=0,
				total_ot=0,
				total_holiday=0,
				total_night=0,
				total_taxable=0,
				total_tax=0,
				total_sss_ee=0,
				total_ph_ee=0,
				total_hd_ee=0,
				gross_comp=0,
				tax_withheld=0,
			),
		)
		bucket.total_basic += float(voucher.get("total_basic_pay") or 0)
		bucket.total_ot += float(voucher.get("total_overtime_pay") or 0)
		bucket.total_holiday += float(voucher.get("total_holiday_pay") or 0)
		bucket.total_night += float(voucher.get("total_night_diff_pay") or 0)
		bucket.total_taxable += float(voucher.get("taxable_income") or 0)
		bucket.total_tax += float(voucher.get("tax") or 0)
		bucket.total_sss_ee += float(voucher.get("ss_ee") or 0) + float(voucher.get("wisp_ee") or 0)
		bucket.total_ph_ee += float(voucher.get("ph_ee") or 0)
		bucket.total_hd_ee += float(voucher.get("hd_ee") or 0)
		bucket.gross_comp += float(voucher.get("taxable_income") or 0)
		bucket.tax_withheld += float(voucher.get("tax") or 0)
	rows = list(grouped.values())
	allowed = None
	for value in params.values():
		if isinstance(value, (list, tuple, set)) and value:
			allowed = {str(item) for item in value}
	if allowed is not None:
		rows = [row for row in rows if str(row.employee) in allowed]
	if params.get("company"):
		rows = [row for row in rows if row.company == params["company"]]
	if not as_dict:
		return [tuple(row.values()) for row in rows]
	return rows


def has_column(doctype, fieldname):
	return True


def save_file(fname, content, dt=None, dn=None, df=None, is_private=0, **kwargs):
	SITE.saved_files.append({"fname": fname, "content": content, "dt": dt, "dn": dn})
	file_doc = _dict(name=f"FILE-{len(SITE.saved_files)}", file_url=f"/private/files/{fname}", file_name=fname)
	SITE.rows["File"].append(file_doc)
	return file_doc


def delete_doc(doctype, name, ignore_permissions=False, **kwargs):
	SITE.deleted_docs.append((doctype, name, ignore_permissions))
	SITE.rows[doctype] = [row for row in SITE.rows.get(doctype, []) if row.get("name") != name]


def whitelist(allow_guest=False, xss_safe=False, methods=None):
	def inner(fn):
		SITE.whitelisted.add(fn)
		if allow_guest:
			SITE.guest_methods.add(fn)
		return fn

	return inner


def is_whitelisted(method):
	# handler.execute_cmd calls this and then the method. Login is required.
	# No report role is checked here.
	is_guest = SITE.session.user == "Guest"
	if method not in SITE.whitelisted or (is_guest and method not in SITE.guest_methods):
		raise PermissionError("Function is not whitelisted.")


def only_for(roles, message=False):
	if SITE.session.user == "Administrator":
		return
	if isinstance(roles, str):
		roles = (roles,)
	if set(roles).isdisjoint(_roles_for(SITE.session.user)):
		if not message:
			raise PermissionError
		throw("This action is only allowed for the statutory report roles.", PermissionError)


def throw(msg, exc=ValidationError, title=None, **kwargs):
	if isinstance(exc, type):
		raise exc(msg)
	exc.args = (msg,)
	raise exc


def get_roles(user=None):
	return _roles_for(user or SITE.session.user)


def has_permission(doctype=None, ptype="read", doc=None, user=None, throw=False, **kwargs):
	user = user or SITE.session.user
	target = doctype
	if target == "Report" or (doc and getattr(doc, "doctype", None) == "Report"):
		report_name = doc if isinstance(doc, str) else getattr(doc, "name", None)
		roles = SITE.report_roles.get(report_name) or set()
		allowed = bool(set(get_roles(user)) & set(roles)) if roles else True
	else:
		allowed = _has_role_perm(target, "select" if ptype == "select" else "read", user)
	if throw and not allowed:
		raise PermissionError(f"No permission for {target}")
	return allowed


def get_attr(method_string):
	app_name = method_string.split(".", 1)[0]
	if app_name not in get_installed_apps():
		raise AppNotInstalledError(app_name)
	module_name, method_name = method_string.rsplit(".", 1)
	return getattr(importlib.import_module(module_name), method_name)


def call(fn, *args, **kwargs):
	if isinstance(fn, str):
		fn = get_attr(fn)
	signature = inspect.signature(fn)
	accepts_var_kw = any(param.kind == inspect.Parameter.VAR_KEYWORD for param in signature.parameters.values())
	if not accepts_var_kw:
		kwargs = {key: value for key, value in kwargs.items() if key in signature.parameters}
	kwargs.pop("ignore_permissions", None)
	kwargs.pop("flags", None)
	return fn(*args, **kwargs)


def execute_cmd(cmd):
	"""Same steps as frappe.handler.execute_cmd for a whitelisted method."""
	method = get_attr(cmd)
	is_whitelisted(method)
	return call(method, **dict(form_dict))


def get_installed_apps():
	return ["frappe", "erpnext", "phpayroll"]


def get_module(name):
	return importlib.import_module(name)


def get_app_path(app, *parts):
	root = str(REPO_ROOT / app)
	return str(Path(root, *parts)) if parts else root


def log_error(*args, **kwargs):
	return None


def cint(value):
	if value in (None, ""):
		return 0
	try:
		return int(value)
	except (TypeError, ValueError):
		return 0


def flt(value, precision=None):
	if value in (None, ""):
		return 0.0
	return float(value)


def getdate(value):
	if isinstance(value, datetime.datetime):
		return value.date()
	if isinstance(value, datetime.date):
		return value
	return datetime.date.fromisoformat(str(value)[:10])


def _(message, *args, **kwargs):
	return message


class Document:
	def __init__(self, *args, **kwargs):
		self.flags = _dict()


class Meta:
	def __init__(self, name):
		self.name = name

	def has_field(self, fieldname):
		return True

	def get_link_fields(self):
		return list(LINK_FIELDS.get(self.name, []))

	def get_permissions(self, parenttype=None):
		return list(PERMISSIONS.get(self.name, []))


class ReportDoc:
	def __init__(self, name):
		self.doctype = "Report"
		self.name = name
		self.roles = [_dict(role=role) for role in sorted(SITE.report_roles.get(name, ()))]

	def is_permitted(self):
		# frappe Report.is_permitted: empty role list allows everyone, otherwise
		# the user needs a role in common with the report.
		allowed = list(SITE.report_roles.get(self.name, ()))
		if not allowed:
			return True
		return bool(set(get_roles()) & set(allowed))


def get_doc(doctype, name=None, **kwargs):
	if doctype == "Report":
		return ReportDoc(name)
	if doctype == "PH Payroll Settings":
		for row in SITE.rows["PH Payroll Settings"]:
			if row.get("name") == name:
				return _dict(row)
	return _dict(name=name, doctype=doctype)


def get_cached_doc(doctype, name=None, **kwargs):
	return get_doc(doctype, name)


def install_stubs():
	frappe_mod = types.ModuleType("frappe")
	frappe_mod.whitelist = whitelist
	frappe_mod.get_all = get_all
	frappe_mod.get_list = get_list
	frappe_mod.get_doc = get_doc
	frappe_mod.get_cached_doc = get_cached_doc
	frappe_mod.get_meta = lambda doctype: Meta(doctype)
	frappe_mod.get_roles = get_roles
	frappe_mod.get_attr = get_attr
	frappe_mod.get_module = get_module
	frappe_mod.get_app_path = get_app_path
	frappe_mod.get_installed_apps = get_installed_apps
	frappe_mod.has_permission = has_permission
	frappe_mod.only_for = only_for
	frappe_mod.throw = throw
	frappe_mod._ = _
	frappe_mod._dict = _dict
	frappe_mod.PermissionError = PermissionError
	frappe_mod.ValidationError = ValidationError
	frappe_mod.AppNotInstalledError = AppNotInstalledError
	frappe_mod.log_error = log_error
	frappe_mod.delete_doc = delete_doc
	frappe_mod.session = SITE.session
	frappe_mod.flags = _dict()
	frappe_mod.response = SITE.response
	frappe_mod.local = _dict(session=SITE.session, role_permissions={})
	frappe_mod.db = types.SimpleNamespace(
		get_value=get_value,
		exists=db_exists,
		sql=db_sql,
		has_column=has_column,
		get_list=get_list,
	)
	frappe_mod.defaults = types.SimpleNamespace(get_user_default=lambda key: None)
	frappe_mod.permissions = types.SimpleNamespace(
		get_user_permissions=lambda user=None: _user_permissions(user or SITE.session.user),
		get_roles=get_roles,
		has_permission=has_permission,
	)
	frappe_mod.share = types.SimpleNamespace(get_shared=lambda *args, **kwargs: [])

	utils_mod = types.ModuleType("frappe.utils")
	utils_mod.flt = flt
	utils_mod.getdate = getdate
	utils_mod.cint = cint
	utils_mod._ = _

	file_manager = types.ModuleType("frappe.utils.file_manager")
	file_manager.save_file = save_file
	file_manager.get_content_hash = lambda content: "hash"

	model_mod = types.ModuleType("frappe.model")
	document_mod = types.ModuleType("frappe.model.document")
	document_mod.Document = Document

	exceptions_mod = types.ModuleType("frappe.exceptions")
	exceptions_mod.PermissionError = PermissionError
	exceptions_mod.ValidationError = ValidationError

	pdffiller_mod = types.ModuleType("pdffiller")
	pdffiller_utils = types.ModuleType("pdffiller.utils")
	designer = types.ModuleType("pdffiller.utils.pdf_designer")
	filler = types.ModuleType("pdffiller.utils.pdf_filler")

	def apply_field_layout(source_path, layout):
		with open(source_path, "rb") as handle:
			return handle.read()

	def fill_pdf(pdf_path, values, readonly_fields=None):
		return b"%PDF-1.4\n"

	designer.apply_field_layout = apply_field_layout
	filler.fill_pdf = fill_pdf
	filler.fill_pdf_fields_only = lambda pdf_path, values: b"%PDF-1.4\n"

	frappe_mod.utils = utils_mod
	sys.modules["frappe"] = frappe_mod
	sys.modules["frappe.utils"] = utils_mod
	sys.modules["frappe.utils.file_manager"] = file_manager
	sys.modules["frappe.model"] = model_mod
	sys.modules["frappe.model.document"] = document_mod
	sys.modules["frappe.exceptions"] = exceptions_mod
	sys.modules["pdffiller"] = pdffiller_mod
	sys.modules["pdffiller.utils"] = pdffiller_utils
	sys.modules["pdffiller.utils.pdf_designer"] = designer
	sys.modules["pdffiller.utils.pdf_filler"] = filler
	return frappe_mod


install_stubs()

import frappe  # noqa: E402

from phpayroll.ph_payroll.report.bir_1601_c.bir_1601_c import export_to_dat as export_1601c_dat  # noqa: E402
from phpayroll.ph_payroll.report.bir_1604_c.bir_1604_c import export_to_dat as export_1604c_dat  # noqa: E402
from phpayroll.ph_payroll.report.pag_ibig_mcrf.pag_ibig_mcrf import export_to_csv as export_mcrf_csv  # noqa: E402
from phpayroll.ph_payroll.report.philhealth_rf_1.philhealth_rf_1 import export_to_csv as export_rf1_csv  # noqa: E402
from phpayroll.ph_payroll.report.sss_r_3.sss_r_3 import export_to_dat as export_sss_dat  # noqa: E402
from phpayroll.ph_payroll.statutory_reports.pdf_forms import export_2316, export_printable_form  # noqa: E402

# phpayroll/ph_payroll/statutory_reports.py also whitelists export_bir_2316_summary_csv
# and export_alphalist_csv with the same missing role check, but the
# statutory_reports/ package shadows that module, so those functions are not
# importable and are not an entry point. They are left untested.

# The handler and the modules share one response object.
form_dict = frappe.form_dict = _dict()
frappe.response = SITE.response


def _load_report_roles():
	rolesets = []
	for name, path in REPORT_JSON.items():
		with open(path, encoding="utf-8") as handle:
			roles = tuple(row["role"] for row in json.load(handle)["roles"])
		SITE.report_roles[name] = set(roles)
		rolesets.append(set(roles))
		for role in roles:
			SITE.rows["Has Role"].append(_dict(parent=name, role=role))
	shared = set.intersection(*rolesets) if rolesets else set()
	if not shared:
		raise RuntimeError("statutory reports declare no shared roles")
	return tuple(sorted(shared))


STATUTORY_ROLES = _load_report_roles()


def _employee(name, company, tin, sss, phic, hdmf, mobile, address, dob, tax):
	return _dict(
		doctype="Employee",
		name=name,
		employee_name=name,
		first_name="First",
		middle_name="M",
		last_name=name,
		date_of_birth=dob,
		date_of_joining=datetime.date(2020, 1, 1),
		relieving_date=None,
		tin=tin,
		sss_no=sss,
		phic_no=phic,
		hdmf_no=hdmf,
		is_mwe=0,
		status="Active",
		company=company,
		reporting_branch=None,
		zip_code="1226",
		permanent_address=address,
		current_address=address,
		cell_number=mobile,
		personal_email=f"{name.lower()}@example.com",
		owner="hr@example.com",
	)


def _slip(employee, company, tax, sss):
	return _dict(
		doctype="Salary Slip",
		name=f"SS-{employee}",
		employee=employee,
		company=company,
		docstatus=1,
		start_date=datetime.date(2025, 6, 1),
		end_date=datetime.date(2025, 6, 30),
		total_basic_pay=20000,
		taxable_income=18000,
		tax=tax,
		ss_ee=sss and 500,
		ss_er=500,
		wisp_ee=0,
		wisp_er=0,
		ec_er=10,
		ph_ee=200,
		ph_er=200,
		hd_ee=100,
		hd_er=100,
		gross_pay=20000,
		net_pay=15000,
	)


def _voucher(employee, company, tax):
	return _dict(
		doctype="Payroll Voucher",
		name=f"PV-{employee}",
		employee=employee,
		employee_name=employee,
		company=company,
		docstatus=1,
		run_type="Regular",
		date_from=datetime.date(2025, 6, 1),
		date_to=datetime.date(2025, 6, 30),
		branch=None,
		total_basic_pay=20000,
		total_overtime_pay=0,
		total_holiday_pay=0,
		total_night_diff_pay=0,
		total_incentive=0,
		taxable_income=18000,
		tax=tax,
		ss_ee=500,
		ss_er=500,
		wisp_ee=0,
		wisp_er=0,
		ec_er=10,
		ph_ee=200,
		ph_er=200,
		hd_ee=100,
		hd_er=100,
		less_cash_advance=0,
		net_pay=15000,
	)


def seed():
	SITE.rows["Employee"] = [
		_employee(
			"EMP-ACME",
			"Acme",
			ACME_TIN,
			ACME_SSS,
			ACME_PHIC,
			ACME_HDMF,
			ACME_MOBILE,
			ACME_ADDRESS,
			ACME_DOB,
			ACME_TAX,
		),
		_employee(
			"EMP-OTHER",
			"OtherCo",
			OTHER_TIN,
			OTHER_SSS,
			OTHER_PHIC,
			OTHER_HDMF,
			OTHER_MOBILE,
			OTHER_ADDRESS,
			OTHER_DOB,
			OTHER_TAX,
		),
		_employee(
			"EMP-VOUCHER",
			"OtherCo",
			VOUCHER_ONLY_TIN,
			VOUCHER_ONLY_SSS,
			"980000000000",
			"980000000000",
			"09179800000",
			"98 Voucher Lane",
			datetime.date(1988, 8, 8),
			VOUCHER_ONLY_TAX,
		),
	]
	SITE.rows["Salary Slip"] = [
		_slip("EMP-ACME", "Acme", ACME_TAX, True),
		_slip("EMP-OTHER", "OtherCo", OTHER_TAX, True),
	]
	SITE.rows["Payroll Voucher"] = [
		_voucher("EMP-ACME", "Acme", ACME_TAX),
		_voucher("EMP-OTHER", "OtherCo", OTHER_TAX),
		_voucher("EMP-VOUCHER", "OtherCo", VOUCHER_ONLY_TAX),
	]
	SITE.rows["Company"] = [
		_dict(name="Acme", company_name="Acme", phone_no="0280000000", email="acme@example.com"),
		_dict(name="OtherCo", company_name="OtherCo", phone_no="0280000001", email="other@example.com"),
	]
	SITE.rows["PH Payroll Settings"] = [
		_dict(
			name="Acme-settings",
			company="Acme",
			sss_employer_no="1111111111",
			philhealth_pen="2222222222",
			pagibig_employer_id="3333333333",
			tin="001122334",
			tin_branch_code="000",
			registered_name="Acme",
			registered_address="Acme HQ",
			rdo_code="039",
			zip_code="1226",
			signatory_name="Ada Admin",
			signatory_title="Treasurer",
		),
		_dict(
			name="OtherCo-settings",
			company="OtherCo",
			sss_employer_no="9999999999",
			philhealth_pen="8888888888",
			pagibig_employer_id="7777777777",
			tin="009988776",
			tin_branch_code="000",
			registered_name="OtherCo",
			registered_address="Other HQ",
			rdo_code="050",
			zip_code="1000",
			signatory_name="Bea Boss",
			signatory_title="Treasurer",
		),
	]
	SITE.rows["File"] = []


def login(user, roles, user_permissions=None):
	SITE.session.user = user
	frappe.session.user = user
	frappe.local.session = frappe.session
	SITE.users[user] = {"roles": list(roles), "user_permissions": user_permissions or {}}
	SITE.reset_effects()
	frappe.response = SITE.response
	form_dict.clear()


def payload_text(result):
	chunks = []
	if result is not None:
		chunks.append(result if isinstance(result, str) else json.dumps(result, default=str))
	filecontent = SITE.response.get("filecontent")
	if filecontent:
		chunks.append(filecontent if isinstance(filecontent, str) else str(filecontent))
	return "\n".join(chunks)


def temp_files():
	return sorted(glob.glob("/tmp/phpayroll*") + glob.glob("/tmp/BIR_*"))


class StatutoryDownloadAuthorizationTest(unittest.TestCase):
	def setUp(self):
		seed()
		self._temps = set(temp_files())

	def tearDown(self):
		for path in temp_files():
			if path not in self._temps:
				try:
					os.remove(path)
				except OSError:
					pass

	def _new_side_effects(self, saved_before, deleted_before, temps_before):
		new_temps = [path for path in temp_files() if path not in temps_before]
		return (
			SITE.saved_files[saved_before:],
			SITE.deleted_docs[deleted_before:],
			new_temps,
		)

	def assert_denied(self, callback):
		saved_before = len(SITE.saved_files)
		deleted_before = len(SITE.deleted_docs)
		temps_before = set(temp_files())
		try:
			result = callback()
		except frappe.PermissionError as exc:
			text = str(exc)
			for secret in OTHER_SECRETS + (ACME_TIN, ACME_SSS, ACME_MOBILE, ACME_DOB_FORM):
				self.assertNotIn(secret, text)
			saved, deleted, temps = self._new_side_effects(saved_before, deleted_before, temps_before)
			self.assertEqual(saved, [], "download wrote a file before refusing")
			self.assertEqual(deleted, [], "download deleted a file before refusing")
			self.assertEqual(temps, [], "download created a file before refusing")
			self.assertFalse(SITE.response.get("filecontent"))
			return
		body = payload_text(result)
		self.fail(
			"signed-in user without a statutory report role received payroll data: "
			+ body[:1200]
		)

	def _month(self, company):
		return {"company": company, "year": 2025, "month": 6}

	def _year(self, company):
		return {"company": company, "year": 2025}

	def _denied_operations(self):
		other = self._month("OtherCo")
		other_year = self._year("OtherCo")
		ops = [
			("export_printable_form:1601C", lambda: export_printable_form(other, "1601C")),
			("export_printable_form:1604C", lambda: export_printable_form(other_year, "1604C")),
			(
				"export_printable_form:2316",
				lambda: export_printable_form(
					{"employee": "EMP-OTHER", "year": 2025, "company": "OtherCo"}, "2316"
				),
			),
			("export_printable_form:SSS_R3", lambda: export_printable_form(other, "SSS R-3")),
			("export_printable_form:PHIC_RF1", lambda: export_printable_form(other, "RF-1")),
			("export_printable_form:HDMF_MCRF", lambda: export_printable_form(other, "MCRF")),
			(
				"export_2316",
				lambda: export_2316({"employee": "EMP-OTHER", "year": 2025}),
			),
			("bir_1601_c.export_to_dat", lambda: export_1601c_dat(json.dumps(other))),
			("bir_1604_c.export_to_dat", lambda: export_1604c_dat(other_year)),
			("sss_r_3.export_to_dat", lambda: export_sss_dat(other)),
			("philhealth_rf_1.export_to_csv", lambda: export_rf1_csv(other)),
			("pag_ibig_mcrf.export_to_csv", lambda: export_mcrf_csv(other)),
		]
		return ops

	def test_report_roles_come_from_the_report_documents(self):
		self.assertEqual(
			set(STATUTORY_ROLES),
			{"HR Manager", "HR User", "System Manager"},
		)

	def test_accounts_user_cannot_download_statutory_forms(self):
		# Accounts User can sign in and has select on Employee, not read,
		# and is not a role on the statutory reports.
		login("accounts@example.com", ["Accounts User"])
		for name, callback in self._denied_operations():
			with self.subTest(operation=name):
				login("accounts@example.com", ["Accounts User"])
				self.assert_denied(callback)

	def test_employee_role_cannot_download_every_employees_return(self):
		# Employee can read Employee and Salary Slip through the standard
		# permission tables, but is not a statutory report role. The download
		# must still refuse instead of returning every employee.
		login("employee@example.com", ["Employee"])
		for name, callback in self._denied_operations():
			with self.subTest(operation=name):
				login("employee@example.com", ["Employee"])
				self.assert_denied(callback)

	def test_payroll_staff_cannot_download_government_ids(self):
		# Payroll Staff can read Payroll Voucher and still cannot open the
		# statutory reports. Voucher read must not authorize the TIN/SSS file.
		login("staff@example.com", ["Payroll Staff"])
		for name, callback in self._denied_operations():
			with self.subTest(operation=name):
				login("staff@example.com", ["Payroll Staff"])
				self.assert_denied(callback)

	def test_http_method_entry_does_not_add_a_role_check(self):
		login("accounts@example.com", ["Accounts User"])
		form_dict.clear()
		form_dict.update(
			{
				"cmd": "phpayroll.ph_payroll.report.sss_r_3.sss_r_3.export_to_dat",
				"filters": json.dumps(self._month("OtherCo")),
			}
		)
		self.assert_denied(lambda: execute_cmd(form_dict["cmd"]))

	def test_guest_is_rejected_by_the_whitelist_gate(self):
		login("Guest", [])
		SITE.session.user = "Guest"
		frappe.session.user = "Guest"
		form_dict.clear()
		form_dict.update(
			{
				"cmd": "phpayroll.ph_payroll.statutory_reports.pdf_forms.export_2316",
				"filters": json.dumps({"employee": "EMP-OTHER", "year": 2025}),
			}
		)
		with self.assertRaises(frappe.PermissionError):
			execute_cmd(form_dict["cmd"])
		self.assertEqual(SITE.saved_files, [])

	def test_hr_user_still_receives_the_company_they_may_read(self):
		login("hr@example.com", ["HR User"])
		dat = export_sss_dat(self._month("Acme"))
		self.assertIn(ACME_SSS, dat)
		self.assertIn(OTHER_SSS, export_sss_dat(self._month("OtherCo")))
		text_1601 = export_1601c_dat(self._month("Acme"))
		self.assertIn(ACME_TIN, text_1601)
		self.assertIn(OTHER_TIN, export_1601c_dat(self._month("OtherCo")))
		certificate = export_2316({"employee": "EMP-ACME", "year": 2025, "company": "Acme"})
		text = payload_text(certificate)
		self.assertIn(ACME_DOB_FORM, text)
		self.assertIn(ACME_TIN[:3], text)
		self.assertIn(ACME_MOBILE, text)

	def test_hr_user_restricted_to_one_company_does_not_receive_the_other(self):
		login("limited@example.com", ["HR User"], user_permissions={"Company": ["Acme"]})
		for name, callback in (
			("sss", lambda: export_sss_dat(self._month("OtherCo"))),
			("1601c", lambda: export_1601c_dat(self._month("OtherCo"))),
			("1604c", lambda: export_1604c_dat(self._year("OtherCo"))),
			("rf1", lambda: export_rf1_csv(self._month("OtherCo"))),
			("mcrf", lambda: export_mcrf_csv(self._month("OtherCo"))),
			("pdf-sss", lambda: export_printable_form(self._month("OtherCo"), "SSS_R3")),
			(
				"pdf-2316",
				lambda: export_2316({"employee": "EMP-OTHER", "year": 2025}),
			),
			(
				"pdf-2316-explicit-company",
				lambda: export_printable_form(
					{"employee": "EMP-OTHER", "year": 2025, "company": "OtherCo"}, "2316"
				),
			),
		):
			with self.subTest(operation=name):
				login("limited@example.com", ["HR User"], user_permissions={"Company": ["Acme"]})
				self._assert_without_secrets(callback, OTHER_SECRETS)

		login("limited@example.com", ["HR User"], user_permissions={"Company": ["Acme"]})
		own = payload_text(export_sss_dat(self._month("Acme")))
		self.assertIn(ACME_SSS, own)
		own_certificate = payload_text(export_2316({"employee": "EMP-ACME", "year": 2025}))
		self.assertIn(ACME_DOB_FORM, own_certificate)
		self.assertIn(ACME_MOBILE, own_certificate)
		own_text = payload_text(export_1601c_dat(self._month("Acme")))
		self.assertIn(ACME_TIN, own_text)
		self.assertNotIn(OTHER_TIN, own_text)

	def _assert_without_secrets(self, callback, secrets):
		saved_before = len(SITE.saved_files)
		deleted_before = len(SITE.deleted_docs)
		temps_before = set(temp_files())
		try:
			result = callback()
		except frappe.PermissionError as exc:
			text = str(exc)
			for secret in secrets:
				self.assertNotIn(secret, text)
			saved, deleted, temps = self._new_side_effects(saved_before, deleted_before, temps_before)
			self.assertEqual(saved, [])
			self.assertEqual(deleted, [])
			self.assertEqual(temps, [])
			return
		except Exception as exc:
			text = str(exc)
			for secret in secrets:
				self.assertNotIn(secret, text)
			saved, deleted, _temps = self._new_side_effects(saved_before, deleted_before, temps_before)
			self.assertEqual(saved, [], "refusing the other company still wrote a file")
			self.assertEqual(deleted, [])
			return
		body = payload_text(result)
		for secret in secrets:
			self.assertNotIn(secret, body)


if __name__ == "__main__":
	unittest.main()
