# Copyright (c) 2026, Agilasoft Technologies Inc. and contributors
# For license information, please see license.txt

"""Authorization spec for payroll entry preparation.

These tests fail while the vulnerability is present. They pass once
prepare_payroll_entry, prepare_salary_slips, and generate_thirteenth_month
refuse callers who are not allowed to write the specific document they
change, and once those methods stop ignoring permissions.

Run from the repository root:

    python -m unittest phpayroll.ph_payroll.test_payroll_run_authorization

The Frappe stand-in below follows the permission steps in Frappe 16.27.1
(frappe/__init__.py, frappe/handler.py, frappe/model/document.py,
frappe/permissions.py, frappe/database/database.py, frappe/model/db_query.py).
It is not a second implementation of payroll math: the assertions call the
product functions, and the stand-in only decides whether a document load,
permission check, insert, or submit is allowed.
"""

from __future__ import annotations

import importlib
import inspect
import sys
import unittest
from copy import deepcopy


COMPANY = "Acme Motors"
STRUCTURE = "PH Bimonthly"
OUTSIDER = "outsider@example.com"
PAYROLL_USER = "payroll@example.com"
ENTRY_ALLOWED = "HR-PRUN-2026-00001"
ENTRY_VICTIM = "HR-PRUN-2026-00002"
EMPLOYEE_OPEN = "HR-EMP-00001"
EMPLOYEE_SECRET = "HR-EMP-00002"
EMPLOYEE_HIDDEN = "HR-EMP-00003"
HOURLY_RATE = 87.5
PERIOD_START = "2026-04-01"
PERIOD_END = "2026-04-15"


class PermissionError(Exception):
	pass


class ValidationError(Exception):
	pass


class DoesNotExistError(Exception):
	pass


class _Dict(dict):
	def __getattr__(self, name):
		return self.get(name)

	def __setattr__(self, name, value):
		self[name] = value


class _Session(_Dict):
	pass


class _Row:
	def __init__(self, **kwargs):
		self.__dict__.update(kwargs)

	def get(self, key, default=None):
		return self.__dict__.get(key, default)


class _Meta:
	def __init__(self, doctype):
		self.name = doctype
		self.issingle = False
		self.is_submittable = doctype in {
			"Salary Structure Assignment",
			"Salary Slip",
			"Additional Salary",
			"Payroll Entry",
		}
		self.is_tree = False


class Document:
	"""Subset of frappe.model.document.Document used by the payroll methods.

	Permission flags follow Document.has_permission, insert, _save, and
	check_docstatus_transition in Frappe 16.27.1.
	"""

	def __init__(self, doctype=None, name=None, **kwargs):
		WORLD.seq += 1
		self.token = WORLD.seq
		self.doctype = doctype
		self.name = name
		self.flags = _Dict()
		self.docstatus = 0
		self.employees = []
		for key, value in kwargs.items():
			setattr(self, key, value)

	def get(self, key, default=None):
		return getattr(self, key, default)

	def set(self, key, value):
		setattr(self, key, value)

	def get_all_children(self, include_computed=False):
		return list(self.employees or [])

	def check_permission(self, permtype="read", permlevel=None):
		if not self.has_permission(permtype):
			raise PermissionError(
				f"No permission for {permtype} on {self.doctype} {self.name or ''}".strip()
			)

	def has_permission(self, permtype="read", *, debug=False, user=None):
		# frappe/model/document.py:407 — ignore_permissions short-circuits the check.
		if self.flags.ignore_permissions:
			return True
		return has_permission(self.doctype, permtype, self, user=user)

	def insert(self, ignore_permissions=None, ignore_links=None, ignore_if_duplicate=False, ignore_mandatory=None, set_name=None, set_child_names=True):
		if ignore_permissions is not None:
			self.flags.ignore_permissions = ignore_permissions
		self.set("__islocal", True)
		self.check_permission("create")
		if not self.name:
			self.name = WORLD.autoname(self.doctype)
		self.docstatus = self.docstatus or 0
		if hasattr(self, "__islocal"):
			delattr(self, "__islocal")
		WORLD.persist(self, action="insert")
		return self

	def save(self, *args, **kwargs):
		ignore_permissions = kwargs.get("ignore_permissions")
		if ignore_permissions is not None:
			self.flags.ignore_permissions = ignore_permissions
		if self.get("__islocal") or not self.get("name"):
			return self.insert(ignore_permissions=ignore_permissions)
		self.check_permission("write")
		previous = WORLD.docstatus_of(self.doctype, self.name)
		if previous == 0 and int(self.docstatus or 0) == 1:
			self.check_permission("submit")
		WORLD.persist(self, action="save")
		return self

	def submit(self):
		self.docstatus = 1
		return self.save()


class Database:
	def exists(self, dt, dn=None, cache=False, *, debug=False):
		if isinstance(dt, dict):
			dt = dict(dt)
			dn = dt.pop("doctype", None) and dn
			# exists({"doctype": ...}) is not used by the methods under test.
		if dt == "DocType":
			return dn if dn in WORLD.installed else None
		row = self.get_value(dt, dn, "name", ignore=True)
		return row

	def get_value(self, doctype, filters=None, fieldname="name", ignore=False, as_dict=False, debug=False, order_by=None, cache=False, for_update=False, **kwargs):
		# frappe/database/database.py get_value does not check permissions.
		rows = WORLD.matching(doctype, filters)
		if not rows:
			return None
		row = rows[0]
		if isinstance(fieldname, (list, tuple)):
			if as_dict:
				return _Dict({name: row.get(name) for name in fieldname})
			return tuple(row.get(name) for name in fieldname)
		return row.get(fieldname)

	def has_column(self, doctype, column):
		return False

	def get_single_value(self, doctype, field):
		return None


class World:
	def __init__(self):
		self.reset()

	def reset(self):
		self.installed = set()
		self.rows = {}
		self.seq = 0
		self.names = {}
		self.checks = []
		self.writes = []
		self.role_perms = {}
		self.user_perms = {}
		self.after_load = None
		self.user = "Guest"

	def autoname(self, doctype):
		self.names[doctype] = self.names.get(doctype, 0) + 1
		return f"{doctype}-{self.names[doctype]}"

	def add(self, doctype, name, **fields):
		self.installed.add(doctype)
		fields["doctype"] = doctype
		fields["name"] = name
		fields.setdefault("docstatus", 0)
		self.rows.setdefault(doctype, {})[name] = fields
		return name

	def matching(self, doctype, filters):
		found = []
		for row in self.rows.get(doctype, {}).values():
			if _match(row, filters):
				found.append(row)
		return found

	def docstatus_of(self, doctype, name):
		row = self.rows.get(doctype, {}).get(name)
		if not row:
			return None
		return int(row.get("docstatus") or 0)

	def materialize(self, doctype, name):
		row = self.rows.get(doctype, {}).get(name)
		if row is None:
			raise DoesNotExistError(doctype + " " + str(name))
		data = deepcopy(row)
		employees = [
			_Row(employee=item["employee"] if isinstance(item, dict) else item)
			for item in data.pop("employees", []) or []
		]
		doc = Document(doctype, data.get("name"))
		for key, value in data.items():
			setattr(doc, key, value)
		doc.employees = employees
		doc.flags = _Dict()
		return doc

	def load(self, doctype, name):
		doc = self.materialize(doctype, name)
		callback = self.after_load
		if callback:
			callback(doctype, name)
		return doc

	def query(self, doctype, filters=None, fields=None, pluck=None):
		rows = []
		for row in self.matching(doctype, filters):
			if pluck:
				rows.append(row.get(pluck))
				continue
			projected = _Dict()
			chosen = fields or ["name"]
			for field in chosen:
				projected[field] = row.get(field)
			rows.append(projected)
		callback = self.after_load
		if callback:
			callback(doctype, None)
		return rows

	def persist(self, doc, action):
		stored = {
			"doctype": doc.doctype,
			"name": doc.name,
			"docstatus": int(doc.docstatus or 0),
		}
		for key, value in doc.__dict__.items():
			if key in {"flags", "employees"} or key.startswith("_"):
				continue
			stored[key] = value
		self.rows.setdefault(doc.doctype, {})[doc.name] = stored
		self.seq += 1
		record = {
			"seq": self.seq,
			"action": action,
			"doctype": doc.doctype,
			"name": doc.name,
			"doc_id": doc.token,
			"employee": getattr(doc, "employee", None),
			"company": getattr(doc, "company", None),
			"base": getattr(doc, "base", None),
			"salary_structure": getattr(doc, "salary_structure", None),
			"from_date": getattr(doc, "from_date", None),
			"amount": getattr(doc, "amount", None),
			"salary_component": getattr(doc, "salary_component", None),
			"docstatus": int(doc.docstatus or 0),
			"ignore_permissions": bool(doc.flags.ignore_permissions),
		}
		previous = next(
			(item for item in self.writes if item["doctype"] == doc.doctype and item["name"] == doc.name),
			None,
		)
		if previous and action == "save":
			previous.update(
				{
					"docstatus": record["docstatus"],
					"base": record["base"],
					"amount": record["amount"],
					"ignore_permissions": previous["ignore_permissions"] or record["ignore_permissions"],
					"doc_id": record["doc_id"],
				}
			)
			return
		self.writes.append(record)

	def record_check(self, doctype, ptype, doc, allowed):
		employees = ()
		doc_name = None
		doc_id = None
		if doc is not None and not isinstance(doc, (str, int)):
			doc_name = getattr(doc, "name", None)
			doc_id = getattr(doc, "token", None)
			employees = tuple(
				row.get("employee") if isinstance(row, dict) else getattr(row, "employee", None)
				for row in (getattr(doc, "employees", None) or [])
			)
			own_employee = getattr(doc, "employee", None)
			if own_employee and own_employee not in employees:
				employees = employees + (own_employee,)
		elif isinstance(doc, str):
			doc_name = doc
		self.seq += 1
		self.checks.append(
			{
				"seq": self.seq,
				"doctype": doctype,
				"ptype": ptype,
				"doc_name": doc_name,
				"doc_id": doc_id,
				"employees": employees,
				"allowed": bool(allowed),
				"user": self.user,
			}
		)

	def grant(self, user, doctype, *ptypes):
		self.role_perms.setdefault(user, {}).setdefault(doctype, set()).update(ptypes)

	def allow_doc(self, user, doctype, name):
		self.user_perms.setdefault(user, {}).setdefault(doctype, set()).add(name)

	def rows_of(self, doctype):
		return [dict(row) for row in self.rows.get(doctype, {}).values()]


WORLD = World()


def _match(row, filters):
	if filters is None:
		return True
	if isinstance(filters, str):
		return row.get("name") == filters
	for key, expected in filters.items():
		actual = row.get(key)
		if isinstance(expected, (list, tuple)):
			op = expected[0]
			value = expected[1]
			if op == "<" and not (actual is not None and actual < value):
				return False
			if op == "<=" and not (actual is not None and str(actual) <= str(value)):
				return False
			if op == "between":
				start, end = value
				if actual is None or not (str(start) <= str(actual) <= str(end)):
					return False
			elif op not in {"<", "<=", "between"}:
				raise AssertionError(f"filter operator {op} is not part of this stand-in")
		elif actual != expected:
			return False
	return True


def _employee_names(doc):
	names = []
	own = getattr(doc, "employee", None)
	if own:
		names.append(own)
	for row in getattr(doc, "employees", None) or []:
		employee = row.get("employee") if isinstance(row, dict) else getattr(row, "employee", None)
		if employee:
			names.append(employee)
	return names


def _user_permissions_allow(user, doc):
	"""Document-level User Permission gate.

	Mirrors frappe/permissions.py has_user_permission: no rules means allow;
	a rule for the document type requires its name; a rule for Employee
	requires each linked employee, including child rows, to be in the list.
	"""
	rules = WORLD.user_perms.get(user) or {}
	if not rules:
		return True
	doctype = doc.doctype
	if doctype in rules:
		allowed = rules[doctype]
		if allowed and (not doc.name or doc.name not in allowed):
			return False
	if "Employee" in rules:
		allowed_employees = rules["Employee"]
		for employee in _employee_names(doc):
			if employee not in allowed_employees:
				return False
	return True


def has_permission(doctype=None, ptype="read", doc=None, user=None, throw=False, *, debug=False, parent_doctype=None, print_logs=True, ignore_share_permissions=False):
	"""frappe.has_permission / frappe.permissions.has_permission.

	A missing document argument uses role permission only. A document name is
	loaded again (get_lazy_doc) before the document check, so a check and a
	later get_doc are different reads.
	"""
	user = user or WORLD.user
	if user == "Administrator":
		allowed = True
		resolved = doc
	else:
		if doc is not None and not isinstance(doc, (str, int)) and getattr(doc, "doctype", None) and (doctype is None or doctype == doc.doctype or not isinstance(doctype, str)):
			if not isinstance(doctype, str):
				doc = doctype
				doctype = doc.doctype
		if isinstance(doc, (str, int)):
			doc = get_doc(doctype, doc)
		if doc is None:
			allowed = ptype in WORLD.role_perms.get(user, {}).get(doctype, set())
			resolved = None
		else:
			role_ok = ptype in WORLD.role_perms.get(user, {}).get(doc.doctype, set())
			allowed = bool(role_ok and _user_permissions_allow(user, doc))
			resolved = doc
	if resolved is not None or doc is None:
		WORLD.record_check(doctype if isinstance(doctype, str) else getattr(doc, "doctype", None), ptype, resolved if resolved is not None else doc, allowed)
	if throw and not allowed:
		raise PermissionError(f"No permission for {ptype} on {doctype}")
	return bool(allowed)


def get_doc(doctype, name=None, **kwargs):
	if isinstance(doctype, dict):
		doc = Document(doctype.get("doctype"))
		for key, value in doctype.items():
			setattr(doc, key, value)
		check_permission = kwargs.get("check_permission")
		if check_permission:
			doc.check_permission(check_permission if isinstance(check_permission, str) else "read")
		return doc
	doc = WORLD.load(doctype, name)
	# frappe/model/document.py get_doc_permission_check: default load does not check.
	check_permission = kwargs.get("check_permission")
	if check_permission:
		doc.check_permission(check_permission if isinstance(check_permission, str) else "read")
	return doc


def get_lazy_doc(doctype, name, *, for_update=None, check_permission=None):
	return get_doc(doctype, name, check_permission=check_permission)


def get_cached_doc(doctype, name=None, **kwargs):
	return get_doc(doctype, name, **kwargs)


def new_doc(doctype):
	doc = Document(doctype)
	doc.set("__islocal", True)
	doc.docstatus = 0
	return doc


def get_all(doctype, *args, **kwargs):
	# frappe/__init__.py get_all forces ignore_permissions before the query.
	kwargs["ignore_permissions"] = True
	filters = kwargs.get("filters")
	fields = kwargs.get("fields")
	pluck = kwargs.get("pluck")
	if args:
		if filters is None and args:
			filters = args[0] if isinstance(args[0], (dict, list)) else filters
	return WORLD.query(doctype, filters=filters, fields=fields, pluck=pluck)


def get_list(doctype, *args, **kwargs):
	ignore = kwargs.pop("ignore_permissions", False)
	if not ignore:
		if not has_permission(doctype, "read", user=WORLD.user):
			raise PermissionError(f"No permission for read on {doctype}")
	return get_all(doctype, *args, **kwargs)


def get_meta(doctype):
	return _Meta(doctype)


def is_table(doctype):
	return False


def whitelist(allow_guest=False, xss_safe=False, methods=None):
	def inner(fn):
		WHITELISTED.add(fn)
		if allow_guest:
			GUEST_METHODS.add(fn)
		return fn

	return inner


def is_whitelisted(method):
	# frappe/__init__.py is_whitelisted: Guest is refused unless allow_guest.
	is_guest = SESSION.get("user") == "Guest"
	if method not in WHITELISTED or (is_guest and method not in GUEST_METHODS):
		raise PermissionError("You are not permitted to access this resource. Login to access")


def get_newargs(fn, kwargs):
	parameters = inspect.signature(fn).parameters
	accepts_var_keyword = any(item.kind == inspect.Parameter.VAR_KEYWORD for item in parameters.values())
	newargs = dict(kwargs) if accepts_var_keyword else {key: value for key, value in kwargs.items() if key in parameters}
	newargs.pop("ignore_permissions", None)
	newargs.pop("flags", None)
	return newargs


def call(fn, **kwargs):
	return fn(**get_newargs(fn, kwargs))


def throw(msg, exc=None, title=None, **kwargs):
	if exc is None:
		exc = ValidationError
	if isinstance(exc, type):
		raise exc(str(msg))
	raise exc


def _(msg, *args, **kwargs):
	return msg


WHITELISTED = set()
GUEST_METHODS = set()
SESSION = _Session(user="Guest")


def _install_frappe():
	import types

	frappe_mod = types.ModuleType("frappe")
	frappe_mod.whitelist = whitelist
	frappe_mod.throw = throw
	frappe_mod._ = _
	frappe_mod.get_doc = get_doc
	frappe_mod.get_lazy_doc = get_lazy_doc
	frappe_mod.get_cached_doc = get_cached_doc
	frappe_mod.new_doc = new_doc
	frappe_mod.get_all = get_all
	frappe_mod.get_list = get_list
	frappe_mod.get_meta = get_meta
	frappe_mod.is_table = is_table
	frappe_mod.has_permission = has_permission
	frappe_mod.call = call
	frappe_mod.PermissionError = PermissionError
	frappe_mod.ValidationError = ValidationError
	frappe_mod.DoesNotExistError = DoesNotExistError
	frappe_mod.session = SESSION
	frappe_mod.flags = _Dict()
	frappe_mod.db = Database()
	frappe_mod.whitelist = whitelist
	defaults = types.ModuleType("frappe.defaults")
	defaults.get_user_default = lambda key: COMPANY if key == "Company" else None
	frappe_mod.defaults = defaults
	utils = types.ModuleType("frappe.utils")

	def flt(value, precision=None):
		try:
			number = float(value or 0)
		except (TypeError, ValueError):
			number = 0.0
		if precision is not None:
			return round(number, precision)
		return number

	def getdate(value):
		return value

	utils.flt = flt
	utils.getdate = getdate
	model = types.ModuleType("frappe.model")
	document_mod = types.ModuleType("frappe.model.document")
	document_mod.Document = Document
	permissions_mod = types.ModuleType("frappe.permissions")
	permissions_mod.has_permission = has_permission
	permissions_mod.get_user_permissions = lambda user=None: {}
	sys.modules["frappe"] = frappe_mod
	sys.modules["frappe.defaults"] = defaults
	sys.modules["frappe.utils"] = utils
	sys.modules["frappe.model"] = model
	sys.modules["frappe.model.document"] = document_mod
	sys.modules["frappe.permissions"] = permissions_mod


def _dispatch(method, user, form):
	"""RPC entry used by /api/method, from frappe/handler.py execute_cmd."""
	SESSION["user"] = user
	WORLD.user = user
	is_whitelisted(method)
	return call(method, **form)


def _load_product():
	root = __file__.rsplit("/phpayroll/ph_payroll/", 1)[0]
	if root not in sys.path:
		sys.path.insert(0, root)
	_install_frappe()
	payroll_run = importlib.import_module("phpayroll.ph_payroll.payroll_run")
	thirteenth = importlib.import_module("phpayroll.ph_payroll.thirteenth_month")
	return payroll_run, thirteenth


PAYROLL_RUN, THIRTEENTH = _load_product()


def _set_user(user):
	SESSION["user"] = user
	WORLD.user = user


def _base_company(engine):
	WORLD.reset()
	_set_user(OUTSIDER)
	for doctype in (
		"DocType",
		"PH Payroll Settings",
		"Salary Structure",
		"Salary Structure Assignment",
		"Salary Slip",
		"Employee",
		"Payroll Entry",
		"Additional Salary",
		"Company",
	):
		WORLD.installed.add(doctype)
	WORLD.add(
		"PH Payroll Settings",
		"SETTINGS-ACME",
		company=COMPANY,
		computation_engine=engine,
		default_salary_structure=STRUCTURE,
		thirteenth_month_cap=90000,
	)
	WORLD.add("Salary Structure", STRUCTURE, is_active="Yes", company=COMPANY)
	WORLD.add("Company", COMPANY, company_name=COMPANY)


def _employee(name, hourly_rate=HOURLY_RATE, branch="Main", status="Active"):
	WORLD.add(
		"Employee",
		name,
		company=COMPANY,
		hourly_rate=hourly_rate,
		reporting_branch=branch,
		status=status,
	)


def _entry(name, employees, start=PERIOD_START, end=PERIOD_END):
	WORLD.add(
		"Payroll Entry",
		name,
		company=COMPANY,
		start_date=start,
		end_date=end,
		employees=[{"employee": employee} for employee in employees],
	)


def _grant_payroll_operator(user, entries=None, employees=None):
	for doctype, ptypes in {
		"Payroll Entry": ("read", "write", "create", "submit"),
		"Employee": ("read",),
		"Salary Structure Assignment": ("read", "write", "create", "submit"),
		"Salary Slip": ("read", "write", "create"),
		"Additional Salary": ("read", "write", "create", "submit"),
	}.items():
		WORLD.grant(user, doctype, *ptypes)
	for name in entries or []:
		WORLD.allow_doc(user, "Payroll Entry", name)
	for name in employees or []:
		WORLD.allow_doc(user, "Employee", name)


def _call(fn):
	writes_before = len(WORLD.writes)
	try:
		result = fn()
	except PermissionError as exc:
		return exc, WORLD.writes[writes_before:]
	return result, WORLD.writes[writes_before:]


def _assert_refused(test, fn):
	result, writes = _call(fn)
	test.assertIsInstance(result, PermissionError, f"call completed and wrote {writes}")
	test.assertEqual(writes, [], f"documents were written before the call was refused: {writes}")


def _assert_assignment_authorized(test, write, entry_name):
	test.assertFalse(write["ignore_permissions"], f"permissions were ignored: {write}")
	test.assertEqual(write["docstatus"], 1, f"assignment was not submitted through the caller's permission: {write}")
	test.assertEqual(write["base"], HOURLY_RATE)
	test.assertEqual(write["salary_structure"], STRUCTURE)
	test.assertEqual(str(write["from_date"]), PERIOD_START)
	write_checks = [
		item
		for item in WORLD.checks
		if item["seq"] < write["seq"]
		and item["allowed"]
		and item["ptype"] == "write"
		and item["doctype"] == "Payroll Entry"
		and item["doc_name"] == entry_name
		and write["employee"] in item["employees"]
	]
	read_checks = [
		item
		for item in WORLD.checks
		if item["seq"] < write["seq"]
		and item["allowed"]
		and item["ptype"] == "read"
		and item["doctype"] == "Employee"
		and item["doc_name"] == write["employee"]
	]
	create_checks = [
		item
		for item in WORLD.checks
		if item["seq"] < write["seq"]
		and item["allowed"]
		and item["ptype"] == "create"
		and item["doctype"] == "Salary Structure Assignment"
		and item["doc_id"] == write["doc_id"]
	]
	submit_checks = [
		item
		for item in WORLD.checks
		if item["allowed"]
		and item["ptype"] == "submit"
		and item["doctype"] == "Salary Structure Assignment"
		and item["doc_id"] == write["doc_id"]
	]
	test.assertTrue(write_checks, f"write was not authorized on the payroll entry that contained {write['employee']}: {WORLD.checks}")
	test.assertTrue(read_checks, f"read was not authorized on employee {write['employee']}: {WORLD.checks}")
	test.assertTrue(create_checks, f"create was not authorized on the inserted assignment: {WORLD.checks}")
	test.assertTrue(submit_checks, f"submit was not authorized on the inserted assignment: {WORLD.checks}")


class TestPayrollEntryPreparationAuthorization(unittest.TestCase):
	def test_signed_in_outsider_cannot_prepare_payroll_entry_over_rpc(self):
		_base_company("Frappe HR Salary Slip")
		_employee(EMPLOYEE_SECRET)
		_entry(ENTRY_VICTIM, [EMPLOYEE_SECRET])
		_set_user(OUTSIDER)

		def run():
			return _dispatch(
				PAYROLL_RUN.prepare_payroll_entry,
				OUTSIDER,
				{"cmd": "phpayroll.ph_payroll.payroll_run.prepare_payroll_entry", "payroll_entry": ENTRY_VICTIM, "ignore_permissions": True},
			)

		_assert_refused(self, run)
		self.assertEqual(WORLD.rows_of("Salary Structure Assignment"), [])

	def test_role_write_does_not_authorize_a_payroll_entry_outside_user_permissions(self):
		_base_company("Frappe HR Salary Slip")
		_employee(EMPLOYEE_OPEN)
		_employee(EMPLOYEE_SECRET)
		_entry(ENTRY_ALLOWED, [EMPLOYEE_OPEN])
		_entry(ENTRY_VICTIM, [EMPLOYEE_SECRET])
		_grant_payroll_operator(OUTSIDER)
		WORLD.allow_doc(OUTSIDER, "Payroll Entry", ENTRY_ALLOWED)
		_set_user(OUTSIDER)
		_assert_refused(self, lambda: PAYROLL_RUN.prepare_payroll_entry(ENTRY_VICTIM))
		self.assertEqual(WORLD.rows_of("Salary Structure Assignment"), [])

	def test_permission_on_one_entry_does_not_authorize_employees_of_another(self):
		_base_company("Frappe HR Salary Slip")
		_employee(EMPLOYEE_OPEN)
		_employee(EMPLOYEE_SECRET)
		_entry(ENTRY_ALLOWED, [EMPLOYEE_OPEN])
		_entry(ENTRY_VICTIM, [EMPLOYEE_SECRET])
		_grant_payroll_operator(PAYROLL_USER, entries=[ENTRY_ALLOWED], employees=[EMPLOYEE_OPEN])
		_set_user(PAYROLL_USER)
		_assert_refused(self, lambda: PAYROLL_RUN.prepare_payroll_entry(ENTRY_VICTIM))
		created = [row["employee"] for row in WORLD.rows_of("Salary Structure Assignment")]
		self.assertNotIn(EMPLOYEE_SECRET, created)
		self.assertNotIn(EMPLOYEE_OPEN, created)

	def test_unreadable_employee_on_an_authorized_entry_is_not_assigned(self):
		_base_company("Frappe HR Salary Slip")
		_employee(EMPLOYEE_OPEN)
		_employee(EMPLOYEE_SECRET)
		_entry(ENTRY_ALLOWED, [EMPLOYEE_OPEN, EMPLOYEE_SECRET])
		_grant_payroll_operator(PAYROLL_USER, entries=[ENTRY_ALLOWED], employees=[EMPLOYEE_OPEN])
		_set_user(PAYROLL_USER)
		_assert_refused(self, lambda: PAYROLL_RUN.prepare_payroll_entry(ENTRY_ALLOWED))
		self.assertEqual(WORLD.rows_of("Salary Structure Assignment"), [])

	def test_missing_employee_read_role_blocks_assignment_even_with_structure_create(self):
		_base_company("Frappe HR Salary Slip")
		_employee(EMPLOYEE_OPEN)
		_entry(ENTRY_ALLOWED, [EMPLOYEE_OPEN])
		WORLD.grant(OUTSIDER, "Payroll Entry", "read", "write")
		WORLD.grant(OUTSIDER, "Salary Structure Assignment", "read", "write", "create", "submit")
		_set_user(OUTSIDER)
		_assert_refused(self, lambda: PAYROLL_RUN.prepare_payroll_entry(ENTRY_ALLOWED))
		self.assertEqual(WORLD.rows_of("Salary Structure Assignment"), [])

	def test_submit_permission_is_required_before_an_assignment_row_exists(self):
		_base_company("Frappe HR Salary Slip")
		_employee(EMPLOYEE_OPEN)
		_entry(ENTRY_ALLOWED, [EMPLOYEE_OPEN])
		_grant_payroll_operator(PAYROLL_USER, entries=[ENTRY_ALLOWED], employees=[EMPLOYEE_OPEN])
		WORLD.role_perms[PAYROLL_USER]["Salary Structure Assignment"].discard("submit")
		_set_user(PAYROLL_USER)
		_assert_refused(self, lambda: PAYROLL_RUN.prepare_payroll_entry(ENTRY_ALLOWED))
		self.assertEqual(WORLD.rows_of("Salary Structure Assignment"), [])

	def test_relookup_uses_the_payroll_entry_that_was_authorized(self):
		_base_company("Frappe HR Salary Slip")
		_employee(EMPLOYEE_OPEN)
		_employee(EMPLOYEE_HIDDEN, hourly_rate=40)
		_entry(ENTRY_ALLOWED, [EMPLOYEE_OPEN])
		_grant_payroll_operator(PAYROLL_USER, entries=[ENTRY_ALLOWED], employees=[EMPLOYEE_OPEN])
		_set_user(PAYROLL_USER)
		state = {"loads": 0}

		def swap(doctype, name):
			if doctype == "Payroll Entry" and name == ENTRY_ALLOWED:
				state["loads"] += 1
				if state["loads"] == 1:
					WORLD.rows["Payroll Entry"][ENTRY_ALLOWED]["employees"] = [{"employee": EMPLOYEE_HIDDEN}]

		WORLD.after_load = swap
		result, writes = _call(lambda: PAYROLL_RUN.prepare_payroll_entry(ENTRY_ALLOWED))
		self.assertNotIsInstance(result, PermissionError, result)
		assignments = [item for item in writes if item["doctype"] == "Salary Structure Assignment"]
		self.assertEqual([item["employee"] for item in assignments], [EMPLOYEE_OPEN])
		for item in assignments:
			_assert_assignment_authorized(self, item, ENTRY_ALLOWED)
		self.assertNotIn(EMPLOYEE_HIDDEN, [row.get("employee") for row in WORLD.rows_of("Salary Structure Assignment")])

	def test_authorized_user_submits_assignment_from_hourly_rate(self):
		_base_company("Frappe HR Salary Slip")
		_employee(EMPLOYEE_OPEN, hourly_rate=HOURLY_RATE)
		_entry(ENTRY_ALLOWED, [EMPLOYEE_OPEN])
		_grant_payroll_operator(PAYROLL_USER, entries=[ENTRY_ALLOWED], employees=[EMPLOYEE_OPEN])
		_set_user(PAYROLL_USER)
		result, writes = _call(lambda: PAYROLL_RUN.prepare_payroll_entry(ENTRY_ALLOWED))
		self.assertNotIsInstance(result, PermissionError, result)
		self.assertEqual(result, {"ok": True})
		assignments = [item for item in writes if item["doctype"] == "Salary Structure Assignment"]
		self.assertEqual(len(assignments), 1)
		_assert_assignment_authorized(self, assignments[0], ENTRY_ALLOWED)

	def test_prepare_salary_slips_refuses_unreadable_employee(self):
		_base_company("Frappe HR Salary Slip")
		_employee(EMPLOYEE_SECRET, branch="Main")
		_grant_payroll_operator(OUTSIDER)
		WORLD.allow_doc(OUTSIDER, "Employee", EMPLOYEE_OPEN)
		_set_user(OUTSIDER)
		_assert_refused(
			self,
			lambda: PAYROLL_RUN.prepare_salary_slips(PERIOD_START, PERIOD_END, "Main", COMPANY),
		)
		self.assertEqual(WORLD.rows_of("Salary Structure Assignment"), [])
		self.assertEqual(WORLD.rows_of("Salary Slip"), [])

	def test_prepare_salary_slips_relookup_does_not_act_on_the_second_query(self):
		_base_company("Frappe HR Salary Slip")
		_employee(EMPLOYEE_OPEN, branch="Main")
		_employee(EMPLOYEE_HIDDEN, branch="Other")
		_grant_payroll_operator(PAYROLL_USER, employees=[EMPLOYEE_OPEN])
		_set_user(PAYROLL_USER)
		state = {"queries": 0}

		def swap(doctype, name):
			if doctype == "Employee" and name is None:
				state["queries"] += 1
				if state["queries"] == 1:
					WORLD.rows["Employee"][EMPLOYEE_OPEN]["reporting_branch"] = "Other"
					WORLD.rows["Employee"][EMPLOYEE_HIDDEN]["reporting_branch"] = "Main"

		WORLD.after_load = swap
		result, writes = _call(lambda: PAYROLL_RUN.prepare_salary_slips(PERIOD_START, PERIOD_END, "Main", COMPANY))
		self.assertNotIsInstance(result, PermissionError, result)
		touched = [item["employee"] for item in writes]
		self.assertIn(EMPLOYEE_OPEN, touched)
		self.assertNotIn(EMPLOYEE_HIDDEN, touched)
		for item in writes:
			self.assertFalse(item["ignore_permissions"], item)
			if item["doctype"] == "Salary Structure Assignment":
				_assert_assignment_authorized_without_entry(self, item)
			if item["doctype"] == "Salary Slip":
				self._assert_slip_authorized(item)

	def test_prepare_salary_slips_does_not_write_an_existing_slip_before_refusal(self):
		_base_company("Frappe HR Salary Slip")
		_employee(EMPLOYEE_OPEN, branch="Main")
		WORLD.add(
			"Salary Slip",
			"SAL-SLIP-1",
			employee=EMPLOYEE_OPEN,
			company=COMPANY,
			start_date=PERIOD_START,
			end_date=PERIOD_END,
			docstatus=0,
			marker="original",
		)
		_grant_payroll_operator(PAYROLL_USER, employees=[EMPLOYEE_OPEN])
		WORLD.role_perms[PAYROLL_USER]["Salary Slip"].discard("write")
		WORLD.role_perms[PAYROLL_USER]["Salary Slip"].discard("create")
		_set_user(PAYROLL_USER)
		_assert_refused(
			self,
			lambda: PAYROLL_RUN.prepare_salary_slips(PERIOD_START, PERIOD_END, "Main", COMPANY),
		)
		self.assertEqual(WORLD.rows["Salary Slip"]["SAL-SLIP-1"]["marker"], "original")
		self.assertEqual(WORLD.rows_of("Salary Structure Assignment"), [])

	def test_authorized_user_prepares_salary_slips_for_the_branch(self):
		_base_company("Frappe HR Salary Slip")
		_employee(EMPLOYEE_OPEN, branch="Main", hourly_rate=HOURLY_RATE)
		_employee(EMPLOYEE_SECRET, branch="Other")
		_grant_payroll_operator(PAYROLL_USER, employees=[EMPLOYEE_OPEN])
		_set_user(PAYROLL_USER)
		result, writes = _call(lambda: PAYROLL_RUN.prepare_salary_slips(PERIOD_START, PERIOD_END, "Main", COMPANY))
		self.assertNotIsInstance(result, PermissionError, result)
		self.assertEqual(result["count"], 1)
		assignments = [item for item in writes if item["doctype"] == "Salary Structure Assignment"]
		slips = [item for item in writes if item["doctype"] == "Salary Slip"]
		self.assertEqual(len(assignments), 1)
		self.assertEqual(len(slips), 1)
		_assert_assignment_authorized_without_entry(self, assignments[0])
		self._assert_slip_authorized(slips[0])
		self.assertNotIn(EMPLOYEE_SECRET, [item["employee"] for item in writes])

	def test_generate_thirteenth_month_refuses_an_outsider(self):
		_base_company("Frappe HR Salary Slip")
		_employee(EMPLOYEE_SECRET)
		WORLD.add(
			"Salary Slip",
			"SAL-SLIP-YEAR",
			employee=EMPLOYEE_SECRET,
			company=COMPANY,
			start_date="2026-01-01",
			end_date="2026-01-15",
			docstatus=1,
			total_basic_pay=12000,
		)
		_set_user(OUTSIDER)
		_assert_refused(self, lambda: THIRTEENTH.generate_thirteenth_month(2026, COMPANY))
		self.assertEqual(WORLD.rows_of("Additional Salary"), [])

	def test_generate_thirteenth_month_relookup_pays_the_authorized_employee_only(self):
		_base_company("Frappe HR Salary Slip")
		_employee(EMPLOYEE_OPEN)
		_employee(EMPLOYEE_HIDDEN, status="Left")
		WORLD.add(
			"Salary Slip",
			"SAL-SLIP-OPEN",
			employee=EMPLOYEE_OPEN,
			company=COMPANY,
			start_date="2026-02-01",
			end_date="2026-02-15",
			docstatus=1,
			total_basic_pay=12000,
		)
		WORLD.add(
			"Salary Slip",
			"SAL-SLIP-HIDDEN",
			employee=EMPLOYEE_HIDDEN,
			company=COMPANY,
			start_date="2026-02-01",
			end_date="2026-02-15",
			docstatus=1,
			total_basic_pay=24000,
		)
		_grant_payroll_operator(PAYROLL_USER, employees=[EMPLOYEE_OPEN])
		_set_user(PAYROLL_USER)
		state = {"queries": 0}

		def swap(doctype, name):
			if doctype == "Employee" and name is None:
				state["queries"] += 1
				if state["queries"] == 1:
					WORLD.rows["Employee"][EMPLOYEE_OPEN]["status"] = "Left"
					WORLD.rows["Employee"][EMPLOYEE_HIDDEN]["status"] = "Active"

		WORLD.after_load = swap
		result, writes = _call(lambda: THIRTEENTH.generate_thirteenth_month(2026, COMPANY))
		self.assertNotIsInstance(result, PermissionError, result)
		created = [item for item in writes if item["doctype"] == "Additional Salary"]
		self.assertEqual([item["employee"] for item in created], [EMPLOYEE_OPEN])
		for item in created:
			self.assertFalse(item["ignore_permissions"], item)
			self.assertEqual(item["docstatus"], 1)
			self.assertEqual(item["amount"], 1000.0)
			self._assert_additional_salary_authorized(item)

	def _assert_slip_authorized(self, write):
		self.assertFalse(write["ignore_permissions"], write)
		self.assertEqual(write["employee"], EMPLOYEE_OPEN)
		read_checks = [
			item
			for item in WORLD.checks
			if item["seq"] < write["seq"]
			and item["allowed"]
			and item["doctype"] == "Employee"
			and item["ptype"] == "read"
			and item["doc_name"] == write["employee"]
		]
		slip_checks = [
			item
			for item in WORLD.checks
			if item["seq"] < write["seq"]
			and item["allowed"]
			and item["doctype"] == "Salary Slip"
			and item["ptype"] in {"create", "write"}
			and item["doc_id"] == write["doc_id"]
		]
		self.assertTrue(read_checks, WORLD.checks)
		self.assertTrue(slip_checks, WORLD.checks)

	def _assert_additional_salary_authorized(self, write):
		read_checks = [
			item
			for item in WORLD.checks
			if item["seq"] < write["seq"]
			and item["allowed"]
			and item["doctype"] == "Employee"
			and item["ptype"] == "read"
			and item["doc_name"] == write["employee"]
		]
		create_checks = [
			item
			for item in WORLD.checks
			if item["seq"] < write["seq"]
			and item["allowed"]
			and item["doctype"] == "Additional Salary"
			and item["ptype"] == "create"
			and item["doc_id"] == write["doc_id"]
		]
		submit_checks = [
			item
			for item in WORLD.checks
			if item["allowed"]
			and item["doctype"] == "Additional Salary"
			and item["ptype"] == "submit"
			and item["doc_id"] == write["doc_id"]
		]
		self.assertTrue(read_checks, WORLD.checks)
		self.assertTrue(create_checks, WORLD.checks)
		self.assertTrue(submit_checks, WORLD.checks)


def _assert_assignment_authorized_without_entry(test, write):
	test.assertFalse(write["ignore_permissions"], write)
	test.assertEqual(write["docstatus"], 1, write)
	test.assertEqual(write["base"], HOURLY_RATE)
	test.assertEqual(write["employee"], EMPLOYEE_OPEN)
	read_checks = [
		item
		for item in WORLD.checks
		if item["seq"] < write["seq"]
		and item["allowed"]
		and item["doctype"] == "Employee"
		and item["ptype"] == "read"
		and item["doc_name"] == write["employee"]
	]
	create_checks = [
		item
		for item in WORLD.checks
		if item["seq"] < write["seq"]
		and item["allowed"]
		and item["doctype"] == "Salary Structure Assignment"
		and item["ptype"] == "create"
		and item["doc_id"] == write["doc_id"]
	]
	submit_checks = [
		item
		for item in WORLD.checks
		if item["allowed"]
		and item["doctype"] == "Salary Structure Assignment"
		and item["ptype"] == "submit"
		and item["doc_id"] == write["doc_id"]
	]
	test.assertTrue(read_checks, WORLD.checks)
	test.assertTrue(create_checks, WORLD.checks)
	test.assertTrue(submit_checks, WORLD.checks)


if __name__ == "__main__":
	unittest.main()
