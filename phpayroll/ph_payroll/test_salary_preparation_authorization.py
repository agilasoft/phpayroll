# Copyright (c) 2026, Agilasoft Technologies Inc. and contributors
# For license information, please see license.txt

"""Authorization tests for salary-slip preparation.

These tests fail while prepare_salary_slips and prepare_payroll_entry create
or submit Salary Structure Assignment and Salary Slip records for a signed-in
user who is not allowed to create those documents. They pass once preparation
checks the caller's permission on each document it writes and does not ignore
that permission.

Run from the repository root:

    python -m unittest phpayroll.ph_payroll.test_salary_preparation_authorization

Frappe is not installed in this environment. The harness below is the request
and permission path from Frappe v16.65.0 (pyproject.toml: frappe>=16,<17),
the salary-document checks from HRMS v16.60.3, and the fiscal-year check from
ERPNext version-16. Citations are on the functions that implement those steps.
"""

from __future__ import annotations

import sys
import types
import unittest
from types import SimpleNamespace


# ---------------------------------------------------------------------------
# Frappe v16.65.0 stand-in. Built from the files read at that tag, not from
# memory of the framework. Only the steps between an RPC argument and a
# persisted salary document are implemented.
# ---------------------------------------------------------------------------


class ValidationError(Exception):
	pass


class PermissionError(Exception):
	pass


class LinkValidationError(ValidationError):
	pass


class DoesNotExistError(Exception):
	pass


class FiscalYearError(ValidationError):
	pass


class Rec(dict):
	"""Attribute access for rows, matching frappe._dict results of get_all."""

	def __getattr__(self, item):
		try:
			return self[item]
		except KeyError as exc:
			raise AttributeError(item) from exc

	def __setattr__(self, key, value):
		self[key] = value


class Flags:
	def __init__(self):
		self.ignore_permissions = False
		self.ignore_mandatory = False
		self.ignore_validate = False
		self.ignore_links = False


class Document:
	def __init__(self, doctype=None, name=None):
		self.doctype = doctype
		self.name = name
		self.docstatus = 0
		self.flags = Flags()

	def get(self, key, default=None):
		return getattr(self, key, default)

	def insert(self, ignore_permissions=None, ignore_mandatory=None, **_kwargs):
		# frappe/model/document.py insert, v16.65.0 lines 702-716:
		# ignore_permissions is stored on flags, then check_permission("create")
		# runs. has_permission returns True immediately when that flag is set
		# (same file, lines 648-649), which is the only permission gate before
		# validate and db_insert.
		if ignore_permissions is not None:
			self.flags.ignore_permissions = ignore_permissions
		if ignore_mandatory is not None:
			self.flags.ignore_mandatory = ignore_mandatory
		self._check("create")
		self._run_controller_validate()
		self._persist(new=True)
		return self

	def save(self, ignore_permissions=None, **_kwargs):
		# frappe/model/document.py _save, v16.65.0 lines 812-823.
		if ignore_permissions is not None:
			self.flags.ignore_permissions = ignore_permissions
		if not self.name or self.name not in DB.by_name:
			return self.insert()
		self._check("write")
		previous = DB.by_name[self.name]["docstatus"]
		# _submit sets docstatus to 1 and save() runs check_docstatus_transition.
		# A draft becoming submitted checks "submit" unless ignore_permissions
		# (document.py _submit 1653-1656, check_docstatus_transition 1412-1417,
		# _check_transition_permission 1442-1445).
		if int(self.docstatus or 0) == 1 and int(previous or 0) == 0:
			self._check("submit")
		elif int(self.docstatus or 0) == 1 and int(previous or 0) == 1:
			self._check("submit")
		self._run_controller_validate()
		self._persist(new=False)
		return self

	def submit(self):
		self.docstatus = 1
		return self.save()

	def _check(self, permtype):
		if self.flags.ignore_permissions:
			return
		if not has_permission(self.doctype, permtype, self):
			raise PermissionError(
				f"No permission for {permtype} on {self.doctype} {self.name or ''} "
				f"employee={getattr(self, 'employee', None)} company={getattr(self, 'company', None)}"
			)

	def _run_controller_validate(self):
		if self.flags.ignore_validate:
			return
		if self.doctype == "Salary Structure Assignment":
			validate_salary_structure_assignment(self)
		elif self.doctype == "Salary Slip":
			validate_salary_slip(self)

	def _persist(self, new):
		if new:
			self.name = self.name or _next_name(self.doctype)
		DB.by_name[self.name] = _snapshot(self)
		DB.save_counts[self.name] = DB.save_counts.get(self.name, 0) + (0 if new else 1)
		if new:
			DB.save_counts[self.name] = 0

	def as_dict(self):
		return _snapshot(self)


class DB:
	by_name: dict[str, Rec] = {}
	order: list[str] = []
	save_counts: dict[str, int] = {}
	seq = 0

	@staticmethod
	def reset():
		DB.by_name = {}
		DB.order = []
		DB.save_counts = {}
		DB.seq = 0


def _snapshot(doc: Document) -> Rec:
	data = {
		key: value
		for key, value in vars(doc).items()
		if key != "flags" and not key.startswith("_")
	}
	data["doctype"] = doc.doctype
	data["name"] = doc.name
	data["docstatus"] = int(doc.docstatus or 0)
	return Rec(data)


def _next_name(doctype: str) -> str:
	DB.seq += 1
	return f"{doctype}-{DB.seq}"


def _matches(row: Rec, filters) -> bool:
	if filters is None:
		return True
	if isinstance(filters, str):
		return row.get("name") == filters
	for key, expected in filters.items():
		value = row.get(key)
		if isinstance(expected, (list, tuple)) and expected:
			op, operand = expected[0], expected[1]
			if op == "<=" and not (value is not None and str(value) <= str(operand)):
				return False
			if op == "<" and not (value is not None and value < operand):
				return False
			if op == ">=" and not (value is not None and str(value) >= str(operand)):
				return False
			if op == "!=" and value == operand:
				return False
			if op not in {"<=", "<", ">=", "!="}:
				return False
		elif value != expected:
			return False
	return True


def _find(doctype, filters=None):
	rows = []
	for name in DB.order:
		row = DB.by_name[name]
		if row.get("doctype") != doctype:
			continue
		if _matches(row, filters):
			rows.append(row)
	return rows


def db_exists(doctype, name=None):
	# DocType existence is the hrms-installed gate in prepare_salary_slips.
	if doctype == "DocType":
		return name in DOCTYPES
	return bool(_find(doctype, name))


def db_get_value(doctype, filters, fieldname="name", as_dict=False, **_kwargs):
	rows = _find(doctype, filters)
	if not rows:
		return None
	row = rows[0]
	if isinstance(fieldname, (list, tuple)):
		if as_dict:
			return Rec({field: row.get(field) for field in fieldname})
		return tuple(row.get(field) for field in fieldname)
	if as_dict:
		return Rec({fieldname: row.get(fieldname)})
	return row.get(fieldname)


def get_all(doctype, *args, **kwargs):
	# frappe/__init__.py get_all, v16.65.0 lines 1397-1419: always sets
	# ignore_permissions and then lists rows. Employee selection therefore
	# does not apply the caller's read permission.
	kwargs["ignore_permissions"] = True
	filters = kwargs.get("filters")
	fields = kwargs.get("fields")
	pluck = kwargs.get("pluck")
	rows = _find(doctype, filters)
	if pluck:
		return [row.get(pluck) for row in rows]
	fields = fields or ["name"]
	out = []
	for row in rows:
		out.append(Rec({field: row.get(field) for field in fields}))
	return out


def get_doc(doctype, name=None, **kwargs):
	# frappe/model/document.py get_doc_permission_check, v16.65.0 lines 393-406:
	# permission is checked only when check_permission is passed. prepare_payroll_entry
	# calls get_doc(doctype, name) without it.
	rows = _find(doctype, name)
	if not rows:
		raise DoesNotExistError(doctype, name)
	doc = _document_from_row(rows[0])
	check = kwargs.get("check_permission")
	if check:
		doc._check(check if isinstance(check, str) else "read")
	return doc


def get_cached_doc(doctype, name):
	return get_doc(doctype, name)


def get_cached_value(doctype, name, fieldname, as_dict=False):
	if name is None:
		rows = _find(doctype, None)
		if not rows:
			return None
		row = rows[0]
	else:
		row = db_get_value(doctype, name, fieldname if isinstance(fieldname, str) else "name", as_dict=False)
		if isinstance(fieldname, str):
			return row
		rows = _find(doctype, name)
		row = rows[0] if rows else None
	if row is None:
		return None
	if isinstance(fieldname, (list, tuple)):
		if as_dict:
			return Rec({field: row.get(field) for field in fieldname})
		return tuple(row.get(field) for field in fieldname)
	return row.get(fieldname)


def new_doc(doctype):
	return Document(doctype, None)


def _document_from_row(row: Rec) -> Document:
	doc = Document(row.get("doctype"), row.get("name"))
	doc.docstatus = int(row.get("docstatus") or 0)
	for key, value in row.items():
		if key in {"doctype", "name", "docstatus"}:
			continue
		setattr(doc, key, value)
	return doc


def _remember(doc: Document):
	if doc.name not in DB.by_name:
		DB.order.append(doc.name)
	DB.by_name[doc.name] = _snapshot(doc)


# Patched onto Document._persist so new names are ordered.
_orig_persist = Document._persist


def _persist(self, new):
	if new and not self.name:
		self.name = _next_name(self.doctype)
	_orig_persist(self, new)
	if self.name not in DB.order:
		DB.order.append(self.name)


Document._persist = _persist


DOCTYPES = {
	"Salary Slip",
	"Salary Structure Assignment",
	"Salary Structure",
	"PH Payroll Settings",
	"Employee",
	"Payroll Entry",
	"Company",
	"Fiscal Year",
	"Payroll Settings",
}

# Role permission is doctype-wide. Document permission is the employee and
# company on the record being written. Frappe checks the document when one is
# passed (frappe/permissions.py has_permission, v16.65.0 lines 81-142).
DOCTYPE_PERMS: dict[str, set[tuple[str, str]]] = {}
DOCUMENT_PERMS: dict[str, set[tuple[str, str, str]]] = {}
INSTALLED_APPS = ["frappe", "erpnext", "hrms", "phpayroll"]


def has_permission(doctype, ptype="read", doc=None, user=None, **_kwargs) -> bool:
	# frappe/permissions.py has_permission, v16.65.0 lines 105-110 and 138-142.
	if not user:
		user = session.user
	if user == "Administrator":
		return True
	if (doctype, ptype) not in DOCTYPE_PERMS.get(user, set()):
		return False
	if doc is None or isinstance(doc, str):
		return True
	employee = doc.get("employee") if not isinstance(doc, dict) else doc.get("employee")
	company = doc.get("company") if not isinstance(doc, dict) else doc.get("company")
	allowed = DOCUMENT_PERMS.get(user)
	if allowed is None:
		return True
	return (doctype, employee, company) in allowed


def throw(msg, exc=ValidationError, **_kwargs):
	# frappe/utils/messages.py throw, v16.65.0 lines 139-170.
	if isinstance(exc, type):
		raise exc(str(msg))
	raise exc


def whitelist(allow_guest=False, xss_safe=False, methods=None):
	# frappe/__init__.py whitelist, v16.65.0 lines 438-482. allow_guest defaults
	# to False, so Guest cannot call the method. No role argument exists.
	if not methods:
		methods = ("GET", "POST", "PUT", "DELETE", "QUERY")

	def inner(fn):
		fn._whitelisted = True
		fn._allow_guest = allow_guest
		fn._http_methods = methods
		return fn

	return inner


def is_whitelisted(method):
	# frappe/__init__.py is_whitelisted, v16.65.0 lines 485-496.
	is_guest = session.user == "Guest"
	if not getattr(method, "_whitelisted", False) or (is_guest and not getattr(method, "_allow_guest", False)):
		throw("You are not permitted to access this resource. Login to access", PermissionError)


def call_whitelisted(user, method, **kwargs):
	"""RPC entry used by /api/method/{method}.

	frappe/api/v1.py handle_rpc_call lines 33-39 delegates to
	frappe/handler.py execute_cmd lines 86-89: is_whitelisted, then
	frappe.call(method, **form_dict). frappe/__init__.py get_newargs lines
	1200-1202 drop ignore_permissions and flags supplied by the caller, so
	those arguments cannot authorize the write. The method itself must.
	"""

	session.user = user
	is_whitelisted(method)
	kwargs.pop("ignore_permissions", None)
	kwargs.pop("flags", None)
	return method(**kwargs)


def _(msg, *args, **kwargs):
	return msg


def getdate(value):
	return value


session = SimpleNamespace(user="Guest")
defaults = SimpleNamespace(get_user_default=lambda key: None)


def _install_frappe_stub():
	existing = sys.modules.get("frappe")
	if existing is not None and not getattr(existing, "_phpayroll_authz_stub", False):
		return

	frappe_mod = types.ModuleType("frappe")
	frappe_mod._phpayroll_authz_stub = True
	frappe_mod.__version__ = "16.65.0"
	frappe_mod.whitelist = whitelist
	frappe_mod.throw = throw
	frappe_mod._ = _
	frappe_mod.PermissionError = PermissionError
	frappe_mod.ValidationError = ValidationError
	frappe_mod.LinkValidationError = LinkValidationError
	frappe_mod.DoesNotExistError = DoesNotExistError
	frappe_mod.get_all = get_all
	frappe_mod.get_doc = get_doc
	frappe_mod.get_cached_doc = get_cached_doc
	frappe_mod.get_cached_value = get_cached_value
	frappe_mod.new_doc = new_doc
	frappe_mod.has_permission = has_permission
	frappe_mod.session = session
	frappe_mod.defaults = defaults
	frappe_mod.flags = SimpleNamespace()
	frappe_mod.db = SimpleNamespace(exists=db_exists, get_value=db_get_value)
	frappe_mod.get_installed_apps = lambda: list(INSTALLED_APPS)

	utils_mod = types.ModuleType("frappe.utils")
	utils_mod.getdate = getdate
	model_mod = types.ModuleType("frappe.model")
	document_mod = types.ModuleType("frappe.model.document")
	document_mod.Document = Document

	frappe_mod.utils = utils_mod
	frappe_mod.model = model_mod
	sys.modules["frappe"] = frappe_mod
	sys.modules["frappe.utils"] = utils_mod
	sys.modules["frappe.model"] = model_mod
	sys.modules["frappe.model.document"] = document_mod


_install_frappe_stub()

from phpayroll.ph_payroll.payroll_run import prepare_payroll_entry, prepare_salary_slips  # noqa: E402


# ---------------------------------------------------------------------------
# Controller checks that decide whether insert actually persists.
# Salary Structure Assignment.validate from HRMS v16.60.3
# hrms/payroll/doctype/salary_structure_assignment/salary_structure_assignment.py
# lines 88-100, 105-143, 145-156, 195-220, 554-559.
# Salary Slip.validate gates from the same tag,
# hrms/payroll/doctype/salary_slip/salary_slip.py lines 135-156, 298-310,
# 315-337, 477-523, 893-915, 2435-2516, and
# hrms/hr/utils.py validate_active_employee lines 772-782,
# hrms/payroll/doctype/salary_slip/salary_slip_loan_utils.py lines 13-19
# (lending not installed, so the loan step returns).
# Fiscal year: erpnext/accounts/utils.py get_fiscal_year on version-16,
# lines 60-136, called when the slip has no payroll period.
# ---------------------------------------------------------------------------


def _link_exists(doctype, name):
	if not name or not db_exists(doctype, name):
		throw(f"Could not find {doctype} {name}", LinkValidationError)


def validate_salary_structure_assignment(doc: Document):
	# document.py _validate_links runs even when ignore_permissions is set
	# (document.py lines 1496-1511). ignore_mandatory only skips empty required
	# fields (document.py lines 1473-1475).
	if not doc.flags.ignore_links:
		_link_exists("Employee", doc.get("employee"))
		_link_exists("Company", doc.get("company"))
		_link_exists("Salary Structure", doc.get("salary_structure"))

	# The in-flight draft is not docstatus 1 until this save finishes, matching
	# validate_dates (salary_structure_assignment.py lines 111-117).
	existing = _find(
		"Salary Structure Assignment",
		{"employee": doc.employee, "from_date": doc.from_date, "docstatus": 1},
	)
	existing = [row for row in existing if row.get("name") != doc.name]
	if existing:
		throw("Salary Structure Assignment for Employee already exists")

	joining, relieving = db_get_value(
		"Employee", doc.employee, ["date_of_joining", "relieving_date"]
	) or (None, None)
	if doc.from_date and joining and str(doc.from_date) < str(joining):
		throw("From Date cannot be before employee's joining Date")
	if doc.from_date and relieving and str(doc.from_date) > str(relieving) and not doc.flags.__dict__.get(
		"old_employee"
	):
		throw("From Date cannot be after employee's relieving Date")

	structure_company = db_get_value("Salary Structure", doc.salary_structure, "company")
	if doc.company != structure_company:
		throw(f"Salary Structure {doc.salary_structure} does not belong to company {doc.company}")

	structure = get_cached_doc("Salary Structure", doc.salary_structure)
	tax_component = None
	for row in structure.get("deductions") or []:
		if int(getattr(row, "variable_based_on_taxable_salary", 0) or 0) and not getattr(
			row, "formula", None
		) and not float(getattr(row, "amount", 0) or 0):
			tax_component = getattr(row, "salary_component", None)
			break
	if tax_component and not doc.get("income_tax_slab"):
		throw("Income Tax Slab is mandatory since the Salary Structure has a tax component")

	if not db_get_value("Employee", doc.employee, "payroll_cost_center"):
		# set_payroll_cost_centers leaves the table empty, and validate_cost_centers
		# returns when the table is empty (lines 202-204).
		pass
	else:
		throw("Cost center percentage was not evaluated for this fixture")

	# Non-zero base evaluates structure rows. Rows with no condition and no
	# formula take the amount (lines 447-463) and do not raise.
	if doc.get("base") and doc.get("salary_structure"):
		for table in ("earnings", "deductions", "employer_contributions"):
			for row in structure.get(table) or []:
				if getattr(row, "condition", None) or (
					getattr(row, "amount_based_on_formula", None) and getattr(row, "formula", None)
				):
					throw("Formula evaluation is not part of this fixture")


def validate_salary_slip(doc: Document):
	if not doc.flags.ignore_links:
		_link_exists("Employee", doc.get("employee"))
		_link_exists("Company", doc.get("company"))
		if doc.get("salary_structure"):
			_link_exists("Salary Structure", doc.salary_structure)

	status = db_get_value("Employee", doc.employee, "status")
	if status == "Inactive":
		throw(f"Transactions cannot be created for an Inactive Employee {doc.employee}")

	joining = db_get_value("Employee", doc.employee, "date_of_joining")
	relieving = db_get_value("Employee", doc.employee, "relieving_date")
	if not joining:
		throw(f"Please set the Date Of Joining for employee {doc.employee}")
	if str(doc.end_date) < str(joining):
		throw("Cannot create Salary Slip for Employee joining after Payroll Period")
	if relieving and str(relieving) < str(doc.start_date):
		throw("Cannot create Salary Slip for Employee who has left before Payroll Period")

	for row in _find(
		"Salary Slip",
		{"employee": doc.employee, "start_date": doc.start_date, "end_date": doc.end_date},
	):
		if row.get("name") != doc.name and int(row.get("docstatus") or 0) != 2:
			throw(f"Salary Slip of employee {doc.employee} already created for this period")

	payroll_settings = _find("Payroll Settings", None)
	if not payroll_settings or not payroll_settings[0].get("payroll_based_on"):
		throw("Please set Payroll based on in Payroll settings")

	# Submitted assignment and submitted active structure, as check_sal_struct
	# requires (salary_slip.py lines 408-439) and set_salary_structure_assignment
	# requires (lines 893-915).
	assignments = [
		row
		for row in _find(
			"Salary Structure Assignment",
			{"employee": doc.employee, "docstatus": 1},
		)
		if str(row.get("from_date")) <= str(doc.start_date)
	]
	if not assignments:
		throw(f"Please assign a Salary Structure for Employee {doc.employee} first")
	structure_name = doc.get("salary_structure") or assignments[-1].get("salary_structure")
	structure = get_doc("Salary Structure", structure_name)
	if int(structure.docstatus or 0) != 1 or structure.get("is_active") != "Yes":
		throw("No active or default Salary Structure found for employee")

	# No payroll_period on the slip payroll_run builds, so year-to-date uses
	# get_fiscal_year and raises FiscalYearError when none covers the date.
	covered = False
	for year in _find("Fiscal Year", None):
		companies = year.get("companies") or []
		if companies and doc.company not in companies:
			continue
		if int(year.get("disabled") or 0):
			continue
		if str(year.get("year_start_date")) <= str(doc.start_date) <= str(year.get("year_end_date")):
			covered = True
			break
	if not covered:
		throw(f"{doc.start_date} is not in any active Fiscal Year for {doc.company}", FiscalYearError)

	if "lending" in INSTALLED_APPS:
		throw("Loan processing would run and was not built into this harness")


def _seed(**rows):
	"""Insert fixture rows directly. These are the company's own records."""
	for name, row in rows.items():
		rec = Rec(row)
		rec["name"] = name
		if name not in DB.by_name:
			DB.order.append(name)
		DB.by_name[name] = rec
		DB.save_counts.setdefault(name, 0)


def _component(name, abbr):
	return SimpleNamespace(
		salary_component=name,
		abbr=abbr,
		amount=0,
		formula=None,
		condition=None,
		amount_based_on_formula=0,
		variable_based_on_taxable_salary=0,
		statistical_component=0,
		do_not_include_in_total=0,
	)


def _permit(user, doctype, ptypes, employees):
	"""employees is a set of (employee, company) the user may act on, or None for any."""
	DOCTYPE_PERMS.setdefault(user, set())
	for ptype in ptypes:
		DOCTYPE_PERMS[user].add((doctype, ptype))
	if employees is not None:
		DOCUMENT_PERMS.setdefault(user, set())
		for ptype in ptypes:
			for employee, company in employees:
				DOCUMENT_PERMS[user].add((doctype, employee, company))


def _base_company(company, structure):
	_seed(
		**{
			company: Rec(
				doctype="Company",
				company_name=company,
				default_currency="PHP",
				default_payroll_payable_account=None,
			),
			structure: Rec(
				doctype="Salary Structure",
				company=company,
				is_active="Yes",
				docstatus=1,
				payroll_frequency="Bimonthly",
				earnings=[_component("Basic Pay", "BP")],
				deductions=[_component("Withholding Tax", "WHT")],
				employer_contributions=[],
			),
			f"SETTINGS-{company}": Rec(
				doctype="PH Payroll Settings",
				company=company,
				computation_engine="Frappe HR Salary Slip",
				default_salary_structure=structure,
				freeze_payroll_voucher=1,
			),
			f"FY-{company}": Rec(
				doctype="Fiscal Year",
				year_start_date="2026-01-01",
				year_end_date="2026-12-31",
				disabled=0,
				companies=[company],
			),
		}
	)


def _employee(name, company, branch, hourly_rate):
	_seed(
		**{
			name: Rec(
				doctype="Employee",
				status="Active",
				company=company,
				reporting_branch=branch,
				hourly_rate=hourly_rate,
				date_of_joining="2020-01-01",
				relieving_date=None,
				payroll_cost_center=None,
				employee_name=name,
			)
		}
	)


def _records(doctype, employee=None):
	rows = _find(doctype, {"employee": employee} if employee else None)
	return rows


def _call(user, method, **kwargs):
	caught = None
	try:
		result = call_whitelisted(user, method, **kwargs)
	except (PermissionError, ValidationError) as exc:
		caught = exc
		result = None
	return result, caught


class TestSalaryPreparationAuthorization(unittest.TestCase):
	def setUp(self):
		DB.reset()
		DOCTYPE_PERMS.clear()
		DOCUMENT_PERMS.clear()
		session.user = "Guest"
		_base_company("Acme", "PH Acme")
		_base_company("OtherCo", "PH Other")
		_employee("EMP-B", "OtherCo", "MNL", 80)
		_employee("EMP-A", "Acme", "MNL", 150)
		_seed(
			**{
				"PAYROLL-SETTINGS": Rec(
					doctype="Payroll Settings",
					payroll_based_on="Leave",
					include_holidays_in_total_working_days=0,
					consider_marked_attendance_on_holidays=0,
					daily_wages_fraction_for_half_day=0.5,
					consider_unmarked_attendance_as="Present",
					show_leave_balances_in_salary_slip=0,
				)
			}
		)
		# EMP-B is stored first so an unauthorized employee is processed before
		# an authorized one. A write of EMP-B before the call refuses is a failure.

	def test_signed_in_user_without_create_permission_cannot_prepare_slips(self):
		# The caller also sends ignore_permissions. get_newargs drops it, and
		# the method must still not write.
		result, _exc = _call(
			"clerk@example.com",
			prepare_salary_slips,
			date_from="2026-06-01",
			date_to="2026-06-15",
			branch="MNL",
			company="Acme",
			ignore_permissions=True,
		)
		self.assertFalse(_records("Salary Structure Assignment"))
		self.assertFalse(_records("Salary Slip"))
		self.assertIsNone(result)

	def test_permission_is_checked_on_the_employee_document_that_is_written(self):
		allowed = {("EMP-A", "Acme")}
		for doctype in ("Salary Slip", "Salary Structure Assignment"):
			_permit(
				"limited@example.com",
				doctype,
				("create", "write", "submit"),
				allowed,
			)
		_call(
			"limited@example.com",
			prepare_salary_slips,
			date_from="2026-06-01",
			date_to="2026-06-15",
			branch="MNL",
			company="Acme",
		)
		self.assertFalse(_records("Salary Structure Assignment", "EMP-B"))
		self.assertFalse(_records("Salary Slip", "EMP-B"))
		# The requested company is Acme, but EMP-B belongs to OtherCo. A check
		# that only looks at the company argument still must not write EMP-B.

	def test_assignment_is_not_submitted_without_submit_permission(self):
		allowed = {("EMP-A", "Acme")}
		_permit("creator@example.com", "Salary Slip", ("create", "write"), allowed)
		_permit(
			"creator@example.com",
			"Salary Structure Assignment",
			("create", "write"),
			allowed,
		)
		# Only the employee this user may create, so a refused submit is the
		# failure mode under test rather than a second employee.
		DB.by_name["EMP-B"]["reporting_branch"] = "CEB"
		_call(
			"creator@example.com",
			prepare_salary_slips,
			date_from="2026-06-01",
			date_to="2026-06-15",
			branch="MNL",
			company="Acme",
		)
		assignments = _records("Salary Structure Assignment", "EMP-A")
		self.assertTrue(assignments, "a user who may create the assignment may leave it as a draft")
		for row in assignments:
			self.assertEqual(int(row.get("docstatus") or 0), 0)
			self.assertEqual(row.get("base"), 150)

	def test_existing_draft_slip_is_not_rewritten_without_write_permission(self):
		_seed(
			**{
				"SSA-EXISTING": Rec(
					doctype="Salary Structure Assignment",
					employee="EMP-A",
					company="Acme",
					salary_structure="PH Acme",
					from_date="2026-06-01",
					docstatus=1,
					base=150,
				),
				"SLIP-EXISTING": Rec(
					doctype="Salary Slip",
					employee="EMP-A",
					company="Acme",
					salary_structure="PH Acme",
					start_date="2026-06-01",
					end_date="2026-06-15",
					docstatus=0,
					posting_date="2026-06-15",
				),
			}
		)
		before = DB.save_counts["SLIP-EXISTING"]
		_call(
			"clerk@example.com",
			prepare_salary_slips,
			date_from="2026-06-01",
			date_to="2026-06-15",
			branch="MNL",
			company="Acme",
		)
		self.assertEqual(DB.save_counts["SLIP-EXISTING"], before)
		self.assertEqual(
			[row["name"] for row in _records("Salary Slip", "EMP-A")],
			["SLIP-EXISTING"],
		)

	def test_payroll_entry_preparation_respects_assignment_permission(self):
		_seed(
			**{
				"PE-1": Rec(
					doctype="Payroll Entry",
					company="Acme",
					start_date="2026-06-01",
					employees=[Rec(employee="EMP-B"), Rec(employee="EMP-A")],
				)
			}
		)
		_call("clerk@example.com", prepare_payroll_entry, payroll_entry="PE-1")
		self.assertFalse(_records("Salary Structure Assignment"))

	def test_payroll_entry_does_not_assign_an_employee_the_caller_cannot_create(self):
		allowed = {("EMP-A", "Acme")}
		_permit(
			"limited@example.com",
			"Salary Structure Assignment",
			("create", "write", "submit"),
			allowed,
		)
		_seed(
			**{
				"PE-2": Rec(
					doctype="Payroll Entry",
					company="Acme",
					start_date="2026-06-01",
					employees=[Rec(employee="EMP-B"), Rec(employee="EMP-A")],
				)
			}
		)
		_call("limited@example.com", prepare_payroll_entry, payroll_entry="PE-2")
		self.assertFalse(_records("Salary Structure Assignment", "EMP-B"))

	def test_permitted_user_can_prepare_slips_for_the_employees_they_may_create(self):
		allowed = {("EMP-A", "Acme")}
		for doctype in ("Salary Slip", "Salary Structure Assignment"):
			_permit(
				"payroll@example.com",
				doctype,
				("create", "write", "submit"),
				allowed,
			)
		DB.by_name["EMP-B"]["reporting_branch"] = "CEB"
		result, exc = _call(
			"payroll@example.com",
			prepare_salary_slips,
			date_from="2026-06-01",
			date_to="2026-06-15",
			branch="MNL",
			company="Acme",
		)
		self.assertIsNone(exc)
		self.assertEqual(result["count"], 1)
		assignments = _records("Salary Structure Assignment", "EMP-A")
		self.assertEqual(len(assignments), 1)
		self.assertEqual(int(assignments[0]["docstatus"]), 1)
		self.assertEqual(assignments[0]["base"], 150)
		self.assertEqual(assignments[0]["salary_structure"], "PH Acme")
		slips = _records("Salary Slip", "EMP-A")
		self.assertEqual(len(slips), 1)
		self.assertEqual(int(slips[0]["docstatus"]), 0)
		self.assertFalse(_records("Salary Slip", "EMP-B"))


if __name__ == "__main__":
	unittest.main()
