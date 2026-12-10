# Copyright (c) 2026, Agilasoft Technologies Inc. and contributors
# For license information, please see license.txt

"""Authorization tests for thirteenth-month Additional Salary generation.

These tests fail while any signed-in user can insert and submit Additional
Salary for every active employee. They are the spec for the fix: refuse
callers who cannot create and submit Additional Salary for the employees and
company being paid, and do not leave a draft behind when submit is refused.

Run:
    python -m unittest phpayroll.ph_payroll.test_thirteenth_month_authorization

The Frappe and Frappe HR processes below are a stand-in of the versions this
app accepts (frappe>=16,<17, exercised against frappe v16.65.0 and hrms
v16.60.3). Each step is the one those releases run between the HTTP call and
a submitted Additional Salary that payroll will pay. The product function
under test is the real generate_thirteenth_month.

Not covered here, same missing check on other whitelisted writers:
prepare_salary_slips, prepare_payroll_entry, run_payroll, run_13th_month,
and recompute_payroll_voucher.
"""

from __future__ import annotations

import copy
import inspect
import sys
import types
import unittest
from dataclasses import dataclass, field


# Roles that hrms v16.60.3 grants on Additional Salary
# (hrms/payroll/doctype/additional_salary/additional_salary.json permissions).
_ADDITIONAL_SALARY_ROLE_PERMS = {
	"System Manager": {"create": 1, "write": 1, "submit": 1, "read": 1},
	"HR User": {"create": 1, "write": 1, "submit": 1, "read": 1},
	"HR Manager": {"create": 1, "write": 1, "submit": 1, "read": 1},
}

# additional_salary.json fields that insert must honor.
_ADDITIONAL_SALARY_REQD = (
	"naming_series",
	"employee",
	"salary_component",
	"amount",
	"company",
	"currency",
)
_ADDITIONAL_SALARY_SELECT_DEFAULTS = {"naming_series": "HR-ADS-.YY.-.MM.-"}
_ADDITIONAL_SALARY_STATIC_DEFAULTS = {
	"overwrite_salary_structure_amount": 1,
	"deduct_full_tax_on_selected_payroll_date": 0,
	"is_recurring": 0,
	"disabled": 0,
}
_LINK_FIELDS = (
	("employee", "Employee"),
	("salary_component", "Salary Component"),
	("company", "Company"),
	("currency", "Currency"),
	("department", "Department"),
	("amended_from", "Additional Salary"),
)


class _dict(dict):
	"""frappe._dict: dict with attribute access, which get_all returns."""

	def __getattr__(self, key):
		if key in self:
			return self[key]
		raise AttributeError(key)

	def __setattr__(self, key, value):
		self[key] = value


class PermissionError(Exception):
	pass


class ValidationError(Exception):
	pass


class MandatoryError(Exception):
	pass


class LinkValidationError(Exception):
	pass


@dataclass
class UserPermission:
	allow: str
	for_value: str
	applicable_for: str = ""


@dataclass
class World:
	"""In-memory site data the generator reads and writes."""

	users: dict = field(default_factory=dict)
	user_permissions: dict = field(default_factory=dict)
	role_perms: dict = field(default_factory=lambda: copy.deepcopy(_ADDITIONAL_SALARY_ROLE_PERMS))
	defaults: dict = field(default_factory=dict)
	doctypes: set = field(
		default_factory=lambda: {
			"Additional Salary",
			"Salary Slip",
			"Employee",
			"Salary Component",
			"Salary Structure",
			"Salary Structure Assignment",
			"Salary Detail",
			"Company",
			"Currency",
		}
	)
	tables: dict = field(default_factory=dict)
	_snapshot: dict | None = None
	_names: int = 0

	def add_user(self, name, roles):
		self.users[name] = list(roles)
		self.user_permissions.setdefault(name, [])

	def add_user_permission(self, user, allow, for_value, applicable_for=""):
		self.user_permissions.setdefault(user, []).append(
			UserPermission(allow=allow, for_value=for_value, applicable_for=applicable_for)
		)

	def grant(self, role, perms):
		self.role_perms.setdefault(role, {}).update(perms)

	def insert_row(self, doctype, row):
		self.tables.setdefault(doctype, []).append(row)
		return row

	def begin(self):
		self._snapshot = copy.deepcopy(self.tables)

	def commit(self):
		self._snapshot = None

	def rollback(self):
		if self._snapshot is not None:
			self.tables = self._snapshot
			self._snapshot = None

	def rows(self, doctype):
		return list(self.tables.get(doctype, []))


WORLD = World()
SESSION = {"user": "Guest"}
WHITELISTED = set()
GUEST_METHODS = set()
ALLOWED_HTTP = {}


def _():
	def inner(message):
		return message

	return inner


def flt(value, precision=None):
	if value in (None, ""):
		number = 0.0
	else:
		number = float(value)
	if precision is None:
		return number
	return round(number, int(precision))


def getdate(value):
	return str(value) if value else value


def whitelist(allow_guest=False, xss_safe=False, methods=None):
	# frappe/__init__.py whitelist(): default allow_guest False, methods include POST.
	if not methods:
		methods = ("GET", "POST", "PUT", "DELETE", "QUERY")
	elif isinstance(methods, str):
		methods = (methods,)
	else:
		methods = tuple(methods)

	def innerfn(fn):
		WHITELISTED.add(fn)
		ALLOWED_HTTP[fn] = methods
		if allow_guest:
			GUEST_METHODS.add(fn)
		return fn

	return innerfn


def is_whitelisted(method):
	# frappe/__init__.py is_whitelisted(): Guest is refused unless allow_guest.
	# No role or DocType permission is checked here.
	is_guest = SESSION["user"] == "Guest"
	if method not in WHITELISTED or (is_guest and method not in GUEST_METHODS):
		raise PermissionError(f"{method.__module__}.{method.__name__} is not whitelisted for {SESSION['user']}")


def is_valid_http_method(method, http_method):
	# frappe/handler.py is_valid_http_method().
	if http_method not in ALLOWED_HTTP[method]:
		raise PermissionError(f"{http_method} is not allowed")


def get_newargs(fn, kwargs):
	# frappe/__init__.py get_newargs(): drop unknown keys, and always drop
	# ignore_permissions and flags so the caller cannot pass them in.
	parameters = dict(inspect.signature(fn).parameters)
	variable = any(parameter.kind == inspect.Parameter.VAR_KEYWORD for parameter in parameters.values())
	newargs = dict(kwargs) if variable else {key: value for key, value in kwargs.items() if key in parameters}
	newargs.pop("ignore_permissions", None)
	newargs.pop("flags", None)
	return newargs


def call(fn, **kwargs):
	return fn(**get_newargs(fn, kwargs))


def throw(message, exc=None):
	raise (exc or ValidationError)(message)


def _match(row, filters):
	if filters is None:
		return True
	if not isinstance(filters, dict):
		return row.get("name") == filters
	for key, expected in filters.items():
		actual = row.get(key)
		if isinstance(expected, (list, tuple)) and expected:
			op = expected[0]
			if op == "between":
				start, end = expected[1]
				if actual is None or not (start <= actual <= end):
					return False
			elif op == "<":
				if actual is None or not (actual < expected[1]):
					return False
			elif op == "<=":
				if actual is None or not (actual <= expected[1]):
					return False
			elif op == ">=":
				if actual is None or not (actual >= expected[1]):
					return False
			else:
				if actual != expected:
					return False
		elif actual != expected:
			return False
	return True


class Database:
	def exists(self, doctype, name=None, cache=False):
		if doctype == "DocType":
			return name if name in WORLD.doctypes else None
		rows = WORLD.tables.get(doctype, [])
		if name is None:
			return rows[0]["name"] if rows else None
		for row in rows:
			if _match(row, name):
				return row.get("name")
		return None

	def get_value(self, doctype, filters, fieldname="name", order_by=None, as_dict=False, cache=False):
		rows = [row for row in WORLD.tables.get(doctype, []) if _match(row, filters)]
		if order_by:
			parts = order_by.split()
			key = parts[0]
			reverse = len(parts) > 1 and parts[1].lower() == "desc"
			rows = sorted(rows, key=lambda row: row.get(key) or "", reverse=reverse)
		if not rows:
			return None
		row = rows[0]
		if fieldname == "*":
			return dict(row)
		if isinstance(fieldname, (list, tuple)):
			values = {name: row.get(name) for name in fieldname} if as_dict else [row.get(name) for name in fieldname]
			return values
		return row.get(fieldname)

	def get_all(self, *args, **kwargs):
		return get_all(*args, **kwargs)

	def set_default(self, key, value):
		# erpnext GlobalDefaults.on_update writes keydict, including currency.
		WORLD.defaults[key] = value


def get_all(doctype, *args, **kwargs):
	# frappe/__init__.py get_all(): forces ignore_permissions and no page limit.
	kwargs["ignore_permissions"] = True
	filters = kwargs.get("filters")
	rows = [row for row in WORLD.tables.get(doctype, []) if _match(row, filters)]
	pluck = kwargs.get("pluck")
	if pluck:
		return [row.get(pluck) for row in rows]
	fields = kwargs.get("fields") or ["name"]
	if fields == "*":
		return [_dict(row) for row in rows]
	return [_dict({name: row.get(name) for name in fields}) for row in rows]


def get_roles(user=None):
	user = user or SESSION["user"]
	return list(WORLD.users.get(user, []))


def _role_allows(user, ptype):
	if user == "Administrator":
		return True
	for role in get_roles(user):
		if WORLD.role_perms.get(role, {}).get(ptype):
			return True
	return False


def _allowed_for(user, link_doctype, parent_doctype):
	# frappe/permissions.py filter_allowed_docs_for_doctype / has_user_permission
	# link-field step. applicable_for blank applies to every DocType.
	allowed = []
	for perm in WORLD.user_permissions.get(user, []):
		if perm.allow != link_doctype:
			continue
		if not perm.applicable_for or perm.applicable_for == parent_doctype:
			allowed.append(perm.for_value)
	return allowed


def user_permitted(doc, user, ptype):
	# frappe/permissions.py has_user_permission(): no rules means allowed.
	perms = WORLD.user_permissions.get(user, [])
	if not perms:
		return True
	for fieldname, options in _LINK_FIELDS:
		allowed = _allowed_for(user, options, doc.doctype)
		if not allowed:
			continue
		value = doc.get(fieldname)
		if value in (None, ""):
			continue
		if str(value) not in allowed:
			return False
	return True


def has_permission(doctype, ptype="read", doc=None, user=None):
	# frappe/permissions.py has_permission() + get_doc_permissions().
	# Document.has_permission short-circuits before this when ignore_permissions is set.
	user = user or SESSION["user"]
	if user == "Administrator":
		return True
	if not _role_allows(user, ptype):
		return False
	if doc is not None and not user_permitted(doc, user, ptype):
		return False
	return True


class Flags(dict):
	def __getattr__(self, name):
		return self.get(name)

	def __setattr__(self, name, value):
		self[name] = value


class Document:
	def __init__(self, doctype):
		self.doctype = doctype
		self.name = None
		self.flags = Flags()
		self.docstatus = 0
		self._action = None

	def get(self, fieldname, default=None):
		return getattr(self, fieldname, default)

	def set(self, fieldname, value):
		setattr(self, fieldname, value)

	def update(self, values):
		for key, value in values.items():
			setattr(self, key, value)
		return self

	def as_dict(self):
		data = {"doctype": self.doctype, "name": self.name, "docstatus": self.docstatus}
		for key, value in self.__dict__.items():
			if key in {"flags", "_action"}:
				continue
			data[key] = value
		return data

	def has_permission(self, permtype="read"):
		# frappe/model/document.py Document.has_permission(): the flag skips the check.
		if self.flags.ignore_permissions:
			return True
		return has_permission(self.doctype, permtype, self)

	def check_permission(self, permtype="read", permlevel=None):
		if not self.has_permission(permtype):
			raise PermissionError(
				f"No {permtype} permission on {self.doctype} {self.get('name') or ''} for {SESSION['user']}"
			)

	def insert(self, ignore_permissions=None, ignore_links=None, ignore_if_duplicate=False, ignore_mandatory=None, set_name=None, set_child_names=True):
		# frappe/model/document.py Document.insert(): the flag is stored on the
		# document and is not cleared after insert.
		if ignore_permissions is not None:
			self.flags.ignore_permissions = ignore_permissions
		if ignore_mandatory is not None:
			self.flags.ignore_mandatory = ignore_mandatory
		self.check_permission("create")
		self._action = "save"
		self._validate_links()
		self._controller_validate()
		self._validate_mandatory()
		if not self.name:
			WORLD._names += 1
			self.name = set_name or f"HR-ADS-25-{WORLD._names:05d}"
		self.docstatus = 0
		_persist(self)
		return self

	def save(self, *args, **kwargs):
		return self._save(*args, **kwargs)

	def _save(self, ignore_permissions=None, ignore_version=None):
		# frappe/model/document.py Document._save(): only overwrites the flag
		# when ignore_permissions is passed. submit() does not pass it.
		if ignore_permissions is not None:
			self.flags.ignore_permissions = ignore_permissions
		self.check_permission("write")
		previous = _stored(self.doctype, self.name)
		previous_status = 0 if previous is None else previous["docstatus"]
		self._check_docstatus_transition(previous_status)
		_persist(self)
		return self

	def _submit(self):
		# frappe/model/document.py Document._submit(): docstatus=1 then save().
		self.docstatus = 1
		return self.save()

	def submit(self):
		return self._submit()

	def _check_docstatus_transition(self, previous_status):
		# frappe/model/document.py check_docstatus_transition() from draft (0)
		# to submitted (1) calls _check_transition_permission("submit").
		if previous_status == 0 and self.docstatus == 1:
			self._action = "submit"
			self.check_permission("submit")

	def _validate_links(self):
		# frappe/model/document.py _validate_links() rejects missing links and
		# copies fetch_from values. type comes from Salary Component so payroll
		# can see an Earning.
		for fieldname, options in _LINK_FIELDS:
			value = self.get(fieldname)
			if not value:
				continue
			if not any(row.get("name") == value for row in WORLD.tables.get(options, [])):
				raise LinkValidationError(f"{options} {value} does not exist")
		employee = _find("Employee", self.employee)
		if employee:
			self.employee_name = employee.get("employee_name")
			self.department = employee.get("department")
		component = _find("Salary Component", self.salary_component)
		if component:
			self.type = component.get("type")

	def _controller_validate(self):
		if self.doctype != "Additional Salary":
			return
		_validate_additional_salary(self)

	def _validate_mandatory(self):
		# frappe/model/document.py _validate_mandatory(): ignore_permissions does
		# not skip this. Only flags.ignore_mandatory does, and the generator does
		# not set it.
		if self.flags.ignore_mandatory or self.doctype != "Additional Salary":
			return
		missing = []
		for fieldname in _ADDITIONAL_SALARY_REQD:
			value = self.get(fieldname)
			if value in (None, "", []):
				missing.append(fieldname)
		if missing:
			raise MandatoryError(", ".join(missing))


def _find(doctype, name):
	for row in WORLD.tables.get(doctype, []):
		if row.get("name") == name:
			return row
	return None


def _stored(doctype, name):
	return _find(doctype, name)


def _persist(doc):
	row = doc.as_dict()
	table = WORLD.tables.setdefault(doc.doctype, [])
	for index, existing in enumerate(table):
		if existing.get("name") == doc.name:
			table[index] = row
			return
	table.append(row)


def _validate_additional_salary(doc):
	# hrms v16.60.3 additional_salary.py AdditionalSalary.validate and the
	# helpers it calls. Steps that do not apply to this generator (referral,
	# employee advance, recurring overlap) are skipped the same way: their
	# conditions are false.
	status = Database().get_value("Employee", doc.employee, "status")
	if status == "Inactive":
		throw(f"Transactions cannot be created for an Inactive Employee {doc.employee}")

	joining, relieving = Database().get_value(
		"Employee", doc.employee, ["date_of_joining", "relieving_date"]
	) or (None, None)
	if not doc.is_recurring and not doc.payroll_date:
		throw("Payroll date is mandatory for non-recurring type additional salaries.")
	if joining and doc.payroll_date and str(doc.payroll_date) < str(joining):
		throw("Payroll date can not be less than employee's joining date.")
	if relieving and doc.payroll_date and str(doc.payroll_date) > str(relieving):
		throw("Payroll date can not be greater than employee's relieving date.")

	structure = Database().get_value(
		"Salary Structure Assignment",
		{"employee": doc.employee, "docstatus": 1, "from_date": ["<=", doc.payroll_date or doc.from_date]},
		"salary_structure",
		order_by="from_date desc",
	)
	if not structure:
		throw(f"There is no Salary Structure assigned to {doc.employee}.")

	if doc.overwrite_salary_structure_amount:
		in_structure = Database().get_value(
			"Salary Detail",
			{"parenttype": "Salary Structure", "parent": structure, "salary_component": doc.salary_component},
			"name",
		)
		if not in_structure:
			doc.overwrite_salary_structure_amount = 0

	if doc.overwrite_salary_structure_amount:
		# validate_duplicate_additional_salary(): a submitted overwrite for the
		# same employee, component, and payroll date is rejected. None exist
		# on the first run, so this does not stop generation.
		for row in WORLD.rows("Additional Salary"):
			if row.get("name") == doc.name:
				continue
			if (
				row.get("salary_component") == doc.salary_component
				and row.get("employee") == doc.employee
				and row.get("overwrite_salary_structure_amount")
				and row.get("docstatus") == 1
				and not row.get("disabled")
				and row.get("payroll_date") == doc.payroll_date
			):
				throw("Duplicate Overwritten Salary")

	if flt(doc.amount) < 0:
		throw("Amount should not be less than zero")

	# validate_tax_component_overwrite / validate_accrual_component read the
	# component and return without throwing when those flags are off.
	if Database().get_value("Salary Component", doc.salary_component, "variable_based_on_taxable_salary"):
		throw("Invalid Additional Salary")
	if Database().get_value("Salary Component", doc.salary_component, "accrual_component"):
		return


def _apply_new_doc_defaults(doc):
	# frappe/model/create_new.py get_static_default_value and get_user_default_value.
	# Select fields take the first option. Link fields take defaults[fieldname]
	# when the user has no User Permission that excludes it. ERPNext maps
	# Global Defaults.default_currency onto the defaults key "currency".
	for fieldname, value in _ADDITIONAL_SALARY_STATIC_DEFAULTS.items():
		setattr(doc, fieldname, value)
	for fieldname, value in _ADDITIONAL_SALARY_SELECT_DEFAULTS.items():
		setattr(doc, fieldname, value)
	currency = WORLD.defaults.get("currency")
	if currency and not _allowed_for(SESSION["user"], "Currency", "Additional Salary"):
		doc.currency = currency
	elif currency:
		allowed = _allowed_for(SESSION["user"], "Currency", "Additional Salary")
		if not allowed or currency in allowed:
			doc.currency = currency


def new_doc(doctype, **kwargs):
	doc = Document(doctype)
	if doctype == "Additional Salary":
		_apply_new_doc_defaults(doc)
	doc.update(kwargs)
	return doc


def get_doc(doctype, name=None):
	if isinstance(doctype, dict):
		doc = Document(doctype.get("doctype"))
		doc.update(doctype)
		return doc
	row = _find(doctype, name)
	if row is None:
		raise ValidationError(f"{doctype} {name} missing")
	doc = Document(doctype)
	doc.update(row)
	return doc


def _install_frappe_stub():
	frappe = types.ModuleType("frappe")
	frappe.whitelist = whitelist
	frappe.is_whitelisted = is_whitelisted
	frappe.call = call
	frappe.throw = throw
	frappe._ = _()
	frappe._dict = _dict
	frappe.get_all = get_all
	frappe.get_roles = get_roles
	frappe.new_doc = new_doc
	frappe.get_doc = get_doc
	frappe.get_cached_doc = get_doc
	frappe.PermissionError = PermissionError
	frappe.ValidationError = ValidationError
	frappe.MandatoryError = MandatoryError
	frappe.db = Database()
	frappe.session = types.SimpleNamespace(user="Guest")
	frappe.flags = Flags()
	frappe.bold = lambda value: str(value)
	frappe.msgprint = lambda *args, **kwargs: None

	utils = types.ModuleType("frappe.utils")
	utils.flt = flt
	utils.getdate = getdate
	frappe.utils = utils

	model = types.ModuleType("frappe.model")
	document_mod = types.ModuleType("frappe.model.document")
	document_mod.Document = Document
	model.document = document_mod

	sys.modules["frappe"] = frappe
	sys.modules["frappe.utils"] = utils
	sys.modules["frappe.model"] = model
	sys.modules["frappe.model.document"] = document_mod


_install_frappe_stub()

from phpayroll.ph_payroll.thirteenth_month import generate_thirteenth_month  # noqa: E402


def _sync_session():
	sys.modules["frappe"].session.user = SESSION["user"]


def post(user, **form):
	"""POST /api/method/phpayroll.ph_payroll.thirteenth_month.generate_thirteenth_month.

	Mirrors frappe/handler.py execute_cmd plus frappe/app.py: an exception
	rolls the transaction back, and a successful POST commits
	(frappe/auth.py UNSAFE_HTTP_METHODS includes POST).
	"""
	SESSION["user"] = user
	_sync_session()
	WORLD.begin()
	try:
		is_whitelisted(generate_thirteenth_month)
		is_valid_http_method(generate_thirteenth_month, "POST")
		result = call(generate_thirteenth_month, **form)
	except Exception:
		WORLD.rollback()
		raise
	else:
		WORLD.commit()
		return result


def payroll_earnings(employee, start_date, end_date):
	"""hrms get_additional_salaries() for earnings: submitted, type Earning,
	not disabled, non-recurring, payroll_date inside the slip period.
	"""
	found = []
	for row in WORLD.rows("Additional Salary"):
		if row.get("employee") != employee:
			continue
		if row.get("docstatus") != 1:
			continue
		if row.get("type") != "Earning":
			continue
		if row.get("disabled"):
			continue
		if row.get("is_recurring"):
			continue
		payroll_date = row.get("payroll_date")
		if payroll_date is None or not (start_date <= payroll_date <= end_date):
			continue
		found.append(row)
	return found


def _reset_world():
	global WORLD
	WORLD = World()
	sys.modules["frappe"].db = Database()
	# Database methods close over the WORLD global, so replacing WORLD is enough
	# as long as Database.exists reads WORLD at call time. It does.


def _seed_company(company, employees):
	"""employees: list of (name, basic_pay or 0). basic_pay is one submitted
	Salary Slip in the year, which is what year_basic_pay sums.
	"""
	WORLD.insert_row("Company", {"name": company, "default_currency": "PHP"})
	WORLD.insert_row(
		"Salary Structure",
		{"name": "PH Bimonthly", "company": company, "is_active": "Yes"},
	)
	for name, basic in employees:
		WORLD.insert_row(
			"Employee",
			{
				"name": name,
				"employee_name": name,
				"status": "Active",
				"company": company,
				"department": "Ops",
				"date_of_joining": "2020-01-01",
				"relieving_date": None,
			},
		)
		WORLD.insert_row(
			"Salary Structure Assignment",
			{
				"name": f"SSA-{name}",
				"employee": name,
				"company": company,
				"salary_structure": "PH Bimonthly",
				"from_date": "2020-01-01",
				"docstatus": 1,
			},
		)
		if basic:
			WORLD.insert_row(
				"Salary Slip",
				{
					"name": f"SAL-{name}",
					"employee": name,
					"company": company,
					"docstatus": 1,
					"start_date": "2025-01-01",
					"end_date": "2025-01-15",
					"total_basic_pay": basic,
				},
			)


def _seed_site():
	_reset_world()
	WORLD.insert_row(
		"Salary Component",
		{
			"name": "13th Month",
			"salary_component": "13th Month",
			"type": "Earning",
			"variable_based_on_taxable_salary": 0,
			"accrual_component": 0,
		},
	)
	WORLD.insert_row(
		"Salary Detail",
		{
			"name": "SD-13",
			"parenttype": "Salary Structure",
			"parent": "PH Bimonthly",
			"salary_component": "13th Month",
		},
	)
	WORLD.insert_row("Currency", {"name": "PHP", "enabled": 1})
	# GlobalDefaults.on_update keydict: "currency" -> default_currency.
	WORLD.defaults["currency"] = "PHP"
	_seed_company("Acme", [("EMP-A", 120000), ("EMP-B", 60000), ("EMP-ZERO", 0)])
	_seed_company("OtherCo", [("EMP-C", 240000)])
	WORLD.add_user("employee@example.com", ["Employee Self Service"])
	WORLD.add_user("hr.acme@example.com", ["HR User"])
	WORLD.add_user_permission("hr.acme@example.com", "Company", "Acme")
	WORLD.add_user("hr.emp-a@example.com", ["HR User"])
	WORLD.add_user_permission("hr.emp-a@example.com", "Employee", "EMP-A")
	WORLD.add_user("hr@example.com", ["HR User"])
	WORLD.add_user("payroll.staff@example.com", ["Payroll Staff"])
	WORLD.grant("Payroll Staff", {"create": 1, "write": 1, "read": 1, "submit": 0})


class TestThirteenthMonthAuthorization(unittest.TestCase):
	def setUp(self):
		_seed_site()

	def test_guest_cannot_call_generator(self):
		with self.assertRaises(PermissionError):
			post("Guest", year="2025", company="Acme")
		self.assertEqual(WORLD.rows("Additional Salary"), [])

	def test_self_service_user_cannot_create_submitted_thirteenth_month(self):
		result = None
		try:
			result = post("employee@example.com", year="2025", company="Acme")
		except PermissionError:
			result = None
		stored = WORLD.rows("Additional Salary")
		self.assertEqual(
			stored,
			[],
			"a user without Additional Salary create/submit permission must not "
			"leave draft or submitted thirteenth-month records",
		)
		payable = []
		for employee in ("EMP-A", "EMP-B", "EMP-C"):
			payable.extend(payroll_earnings(employee, "2025-12-01", "2025-12-31"))
		self.assertEqual(payable, [])
		if result is not None:
			self.assertEqual(result.get("created"), [])
			self.assertEqual(result.get("count"), 0)

	def test_hr_user_of_one_company_cannot_generate_for_another_company(self):
		try:
			post("hr.acme@example.com", year="2025", company="OtherCo")
		except PermissionError:
			pass
		other = [row for row in WORLD.rows("Additional Salary") if row.get("company") == "OtherCo" or row.get("employee") == "EMP-C"]
		self.assertEqual(
			other,
			[],
			"permission for Acme must not create Additional Salary for OtherCo",
		)

	def test_hr_user_of_one_employee_cannot_generate_for_another_employee(self):
		try:
			post("hr.emp-a@example.com", year="2025", company="Acme")
		except PermissionError:
			pass
		others = [row for row in WORLD.rows("Additional Salary") if row.get("employee") != "EMP-A"]
		self.assertEqual(
			others,
			[],
			"permission for EMP-A must not create Additional Salary for EMP-B",
		)
		for row in WORLD.rows("Additional Salary"):
			self.assertEqual(row.get("employee"), "EMP-A")

	def test_create_without_submit_does_not_leave_additional_salary(self):
		try:
			post("payroll.staff@example.com", year="2025", company="Acme")
		except PermissionError:
			pass
		self.assertEqual(
			WORLD.rows("Additional Salary"),
			[],
			"a caller who cannot submit Additional Salary must not leave a draft "
			"or a submitted thirteenth-month record",
		)

	def test_hr_user_can_generate_submitted_pay_for_allowed_company(self):
		result = post("hr@example.com", year="2025", company="Acme")
		by_employee = {row["employee"]: row for row in WORLD.rows("Additional Salary")}
		self.assertEqual(set(by_employee), {"EMP-A", "EMP-B"})
		self.assertEqual(by_employee["EMP-A"]["amount"], 10000.0)
		self.assertEqual(by_employee["EMP-B"]["amount"], 5000.0)
		self.assertEqual(by_employee["EMP-A"]["docstatus"], 1)
		self.assertEqual(by_employee["EMP-B"]["docstatus"], 1)
		self.assertEqual(by_employee["EMP-A"]["salary_component"], "13th Month")
		self.assertEqual(by_employee["EMP-A"]["type"], "Earning")
		self.assertEqual(by_employee["EMP-A"]["payroll_date"], "2025-12-24")
		self.assertEqual(result["count"], 2)
		paid = payroll_earnings("EMP-A", "2025-12-01", "2025-12-31")
		self.assertEqual(len(paid), 1)
		self.assertEqual(paid[0]["amount"], 10000.0)
		self.assertEqual(payroll_earnings("EMP-A", "2025-11-01", "2025-11-30"), [])

	def test_form_cannot_pass_ignore_permissions(self):
		# get_newargs drops ignore_permissions. A self-service user stays refused.
		try:
			post("employee@example.com", year="2025", company="Acme", ignore_permissions=True)
		except PermissionError:
			pass
		self.assertEqual(WORLD.rows("Additional Salary"), [])


if __name__ == "__main__":
	unittest.main()
