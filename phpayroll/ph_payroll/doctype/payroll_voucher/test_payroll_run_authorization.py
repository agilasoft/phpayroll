# -*- coding: utf-8 -*-
# Copyright (c) 2026, Agilasoft Technologies Inc. and Contributors
# See license.txt
"""Authorization tests for payroll run entry points.

These tests exercise the whitelisted methods the desk calls
(payroll_voucher_list.js / payroll_voucher.js) through the same gate as
frappe.handler.execute_cmd: is_whitelisted, then frappe.call, which drops
ignore_permissions from the request.

The permission stand-in follows Frappe v16.65.0
(314dec450f578db4f4cd1987b152563648b32010):

- frappe/__init__.py whitelist / is_whitelisted: any non-Guest session may
  call a method decorated with @frappe.whitelist() (allow_guest is false).
- frappe/__init__.py get_all forces ignore_permissions=True; get_list does not.
- frappe/handler.py execute_cmd calls is_whitelisted then frappe.call.
- frappe/__init__.py get_newargs pops ignore_permissions from RPC kwargs.
- frappe/model/document.py Document.has_permission returns True when
  flags.ignore_permissions is set; insert/save call check_permission("create")
  or check_permission("write") only after that flag is applied.
- frappe/model/document.py get_doc_permission_check does not check permission
  unless check_permission is passed. get_doc of an existing voucher therefore
  does not prove the caller may read it.
- frappe/permissions.py has_permission: Administrator is allowed; otherwise
  role permissions apply, and a document the caller is not allowed to read
  (User Permission on the document or its Employee link) is denied.

Payroll Voucher role permissions are the ones in payroll_voucher.json.
Employee read is granted to payroll roles and to Employee, then narrowed by
User Permission the way Frappe does when a user is restricted to one employee.

Untested whitelisted helpers in payroll_voucher.py that do not share this
bypass: test_specific_cash_advance, debug_cash_advance_liquidations,
test_cash_advance_data, and get_cash_advance_summary. They read through
frappe.db.get_list, which is frappe.get_list and therefore checks permission
(frappe/database/database.py get_list, frappe/model/qb_query.py execute).
test_fetch_cash_advance_with_deductions is also untested: it leaks Cash
Advance rows via get_all(..., ignore_permissions=True) but does not return
payroll amounts or save a Payroll Voucher.
"""

from __future__ import annotations

import copy
import datetime
import inspect
import sys
import types
import unittest


BRANCH = "Main"
COMPANY = "Acme"
DATE_FROM = "2026-06-01"
DATE_TO = "2026-06-01"
EMP_A = "EMP-A"
EMP_B = "EMP-B"
EMP_LEFT = "EMP-LEFT"

EMPLOYEE_USER = "employee.user@example.com"
PAYROLL_STAFF_USER = "payroll.staff@example.com"
LIMITED_MANAGER = "payroll.limited@example.com"
PAYROLL_MANAGER = "payroll.manager@example.com"

# payroll_voucher.json permissions (permlevel 0).
PAYROLL_VOUCHER_PERMS = {
	"System Manager": {"create", "delete", "email", "export", "print", "read", "report", "share", "write"},
	"HR User": {"create", "delete", "email", "export", "print", "read", "report", "share", "write"},
	"Payroll Staff": {"email", "print", "read", "submit", "write"},
	"Payroll Supervisor": {
		"create", "delete", "email", "export", "print", "read", "report", "share", "submit", "write",
	},
	"Payroll Manager": {
		"create", "delete", "email", "export", "print", "read", "report", "share", "submit", "write",
	},
}

# Role grant before User Permission narrowing. Payroll Staff can read employees
# but cannot create a Payroll Voucher (see PAYROLL_VOUCHER_PERMS).
EMPLOYEE_PERMS = {
	"System Manager": {"read", "write", "create"},
	"HR User": {"read", "write", "create"},
	"Payroll Manager": {"read", "write", "create"},
	"Payroll Supervisor": {"read", "write", "create"},
	"Payroll Staff": {"read"},
	"Employee": {"read"},
}

HRMS_DOC_PERMS = {
	"System Manager": {"read", "write", "create", "submit"},
	"HR User": {"read", "write", "create", "submit"},
	"Payroll Manager": {"read", "write", "create", "submit"},
	"Payroll Supervisor": {"read", "write", "create", "submit"},
}

PERM_TABLES = {
	"Payroll Voucher": PAYROLL_VOUCHER_PERMS,
	"Employee": EMPLOYEE_PERMS,
	"Salary Slip": HRMS_DOC_PERMS,
	"Additional Salary": HRMS_DOC_PERMS,
	"Salary Structure Assignment": HRMS_DOC_PERMS,
	"Payroll Entry": HRMS_DOC_PERMS,
}

USER_ROLES = {
	EMPLOYEE_USER: ["Employee"],
	PAYROLL_STAFF_USER: ["Payroll Staff"],
	LIMITED_MANAGER: ["Payroll Manager"],
	PAYROLL_MANAGER: ["Payroll Manager"],
}

# Frappe User Permission: documents the user is allowed to read.
USER_PERMISSIONS = {
	EMPLOYEE_USER: {"Employee": {EMP_A}},
	LIMITED_MANAGER: {"Employee": {EMP_A}},
}

CONTROLLERS = {}
WHITELISTED = set()
GUEST_METHODS = set()


class PermissionError(Exception):
	pass


class ValidationError(Exception):
	pass


class DoesNotExistError(Exception):
	pass


class _dict(dict):
	def __getattr__(self, key):
		if key.startswith("_"):
			raise AttributeError(key)
		try:
			return self[key]
		except KeyError as exc:
			raise AttributeError(key) from exc

	def __setattr__(self, key, value):
		self[key] = value


def _translate(text, *args, **kwargs):
	return text


def cint(value, default=0):
	# frappe/utils/data.py cint
	if value is None:
		return default
	try:
		return int(value)
	except Exception:
		try:
			return int(float(value))
		except Exception:
			return default


def flt(value, precision=None, rounding_method=None):
	# frappe/utils/data.py flt, without the rounding helper (callers here pass no precision).
	if value is None:
		return 0.0
	if isinstance(value, str):
		value = value.replace(",", "")
	try:
		return float(value)
	except Exception:
		return 0.0


def getdate(value=None, parse_day_first=False):
	# frappe/utils/data.py getdate for ISO dates used by payroll.
	if not value:
		return datetime.date.today()
	if isinstance(value, datetime.datetime):
		return value.date()
	if isinstance(value, datetime.date):
		return value
	return datetime.date.fromisoformat(str(value)[:10])


def get_datetime(value=None):
	# frappe/utils/data.py get_datetime for ISO strings used by time in/out.
	if value is None:
		return datetime.datetime.now()
	if isinstance(value, datetime.datetime):
		return value
	if isinstance(value, datetime.date):
		return datetime.datetime.combine(value, datetime.time())
	text = str(value)
	try:
		return datetime.datetime.fromisoformat(text)
	except ValueError:
		return datetime.datetime.fromisoformat(text.replace(" ", "T"))


def time_diff_in_hours(end, start):
	# frappe/utils/data.py time_diff_in_hours
	delta = get_datetime(end) - get_datetime(start)
	return round(float(delta.total_seconds()) / 3600, 6)


def now_datetime():
	return datetime.datetime.now()


def add_days(value, days):
	return getdate(value) + datetime.timedelta(days=int(days))


def get_first_day(dt, d_years=0, d_months=0, as_str=False):
	# frappe/utils/data.py get_first_day
	dt = getdate(dt)
	overflow_years, month = divmod(dt.month + d_months - 1, 12)
	year = dt.year + d_years + overflow_years
	day = datetime.date(year, month + 1, 1)
	return day.isoformat() if as_str else day


def get_last_day(dt):
	# frappe/utils/data.py get_last_day
	return get_first_day(dt, 0, 1) + datetime.timedelta(-1)


def fmt_money(amount, *args, **kwargs):
	return str(amount)


def throw(msg, exc=None, title=None, **kwargs):
	if exc is None:
		exc = ValidationError
	if isinstance(exc, type):
		raise exc(msg)
	raise exc


def whitelist(allow_guest=False, xss_safe=False, methods=None):
	# frappe/__init__.py whitelist: registers the callable; no role check.
	def inner(fn):
		WHITELISTED.add(fn)
		if allow_guest:
			GUEST_METHODS.add(fn)
		return fn

	return inner


def is_whitelisted(method):
	# frappe/__init__.py is_whitelisted
	is_guest = session["user"] == "Guest"
	if method not in WHITELISTED or (is_guest and method not in GUEST_METHODS):
		raise PermissionError("Method not allowed")


def get_roles(username=None):
	# frappe/permissions.py get_roles: Guest only for Guest; every other user
	# also receives All, Guest, and Desk User.
	user = username or session["user"]
	if user == "Guest" or not user:
		return ["Guest"]
	roles = list(USER_ROLES.get(user, []))
	for automatic in ("All", "Guest", "Desk User"):
		if automatic not in roles:
			roles.append(automatic)
	return roles


def _doc_name(doc):
	if doc is None:
		return None
	if isinstance(doc, str):
		return doc
	return doc.get("name")


def _employee_of(doc):
	if doc is None or isinstance(doc, str):
		return None
	return doc.get("employee")


def user_may_access_document(user, doctype, doc):
	"""User Permission on the document itself and on its Employee link.

	Mirrors frappe/permissions.py has_user_permission steps 1 and 2 for the
	link field these payroll documents use. apply_strict_user_permissions is
	off, so an empty link is not rejected.
	"""
	allowed = USER_PERMISSIONS.get(user) or {}
	if not allowed:
		return True
	if doctype in allowed:
		name = _doc_name(doc)
		if name and str(name) not in allowed[doctype]:
			return False
	if "Employee" in allowed and doctype != "Employee":
		employee = _employee_of(doc)
		if employee and str(employee) not in allowed["Employee"]:
			return False
	return True


def has_permission(doctype=None, ptype="read", doc=None, user=None, throw=False, **kwargs):
	# frappe/__init__.py has_permission -> frappe/permissions.py has_permission
	user = user or session["user"]
	if user == "Administrator":
		return True
	if ptype == "select":
		ptype = "read"
	roles = get_roles(user)
	table = PERM_TABLES.get(doctype, {})
	role_ok = any(ptype in table.get(role, ()) for role in roles)
	if doc is not None:
		ok = bool(role_ok) and user_may_access_document(user, doctype, doc)
	else:
		ok = bool(role_ok)
	if throw and not ok:
		raise PermissionError(f"No permission for {doctype}")
	return ok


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


def _match_value(actual, expected):
	if isinstance(expected, (list, tuple)) and expected and isinstance(expected[0], str):
		op = expected[0]
		if op in {"<=", ">=", "<", ">", "!=", "between", "in"}:
			left = _as_date(actual)
			if op == "in":
				return actual in expected[1]
			if op == "between":
				start, end = expected[1]
				if left and _as_date(start) and _as_date(end):
					return _as_date(start) <= left <= _as_date(end)
				return False
			right = expected[1]
			right_date = _as_date(right)
			if left and right_date and op in {"<=", ">=", "<", ">"}:
				if op == "<=":
					return left <= right_date
				if op == ">=":
					return left >= right_date
				if op == "<":
					return left < right_date
				if op == ">":
					return left > right_date
			if op == "!=":
				return actual != right
			if op == "<=":
				return actual <= right
			if op == ">=":
				return actual >= right
			if op == "<":
				return actual < right
			if op == ">":
				return actual > right
	actual_date = _as_date(actual)
	expected_date = _as_date(expected)
	if actual_date and expected_date and not isinstance(expected, datetime.datetime):
		if isinstance(expected, datetime.date) or (isinstance(expected, str) and len(str(expected)) <= 10):
			if isinstance(actual, str) and len(actual) <= 10 or isinstance(actual, datetime.date):
				return actual_date == expected_date
	return actual == expected


def _query(doctype, filters=None):
	rows = []
	for name, record in STORE.records.get(doctype, {}).items():
		row = _dict(copy.deepcopy(record))
		row["name"] = name
		row["doctype"] = doctype
		if filters:
			if isinstance(filters, str):
				if name != filters:
					continue
			else:
				matched = True
				for key, expected in filters.items():
					if not _match_value(row.get(key), expected):
						matched = False
						break
				if not matched:
					continue
		rows.append(row)
	return rows


def _project(rows, fields=None, pluck=None):
	if pluck:
		return [row.get(pluck) for row in rows]
	if not fields:
		fields = ["name"]
	if isinstance(fields, str):
		fields = [fields]
	projected = []
	for row in rows:
		item = _dict()
		for field in fields:
			item[field] = row.get(field)
		projected.append(item)
	return projected


def get_list(doctype, *args, **kwargs):
	# frappe/model/qb_query.py DatabaseQuery.execute: ignore_permissions defaults
	# to False and check_select_permission raises PermissionError. User Permission
	# rows are then excluded (query.py add_permission_conditions).
	ignore_permissions = kwargs.get("ignore_permissions", False)
	if not ignore_permissions and not has_permission(doctype, "read", user=kwargs.get("user")):
		raise PermissionError(f"Insufficient Permission for {doctype}")
	rows = _query(doctype, kwargs.get("filters"))
	if not ignore_permissions:
		user = kwargs.get("user") or session["user"]
		rows = [row for row in rows if user_may_access_document(user, doctype, row)]
	return _project(rows, kwargs.get("fields"), kwargs.get("pluck"))


def get_all(doctype, *args, **kwargs):
	# frappe/__init__.py get_all
	kwargs["ignore_permissions"] = True
	kwargs.setdefault("limit_page_length", 0)
	return get_list(doctype, *args, **kwargs)


def get_value(doctype, filters, fieldname="name", as_dict=False, **kwargs):
	rows = _query(doctype, filters)
	if not rows:
		return None
	row = rows[0]
	if isinstance(fieldname, (list, tuple)):
		if as_dict:
			return _dict({field: row.get(field) for field in fieldname})
		return tuple(row.get(field) for field in fieldname)
	return row.get(fieldname)


def db_sql(query, params=None, as_dict=False, **kwargs):
	# Only the statements payroll_voucher.py issues on this path.
	text = query if isinstance(query, str) else ""
	if "tabPayroll Item" in text and "sum_" in text:
		rows = [_dict(sum_basic_pay=12000.0)]
	else:
		rows = []
	if as_dict:
		return rows
	return [tuple(row.values()) for row in rows]


def db_exists(doctype, name=None, **kwargs):
	if doctype == "DocType":
		return name in STORE.doctypes
	if name is None:
		return doctype in STORE.doctypes or doctype in STORE.records
	if isinstance(name, dict):
		return bool(_query(doctype, name))
	return name in STORE.records.get(doctype, {})


class DB:
	get_value = staticmethod(get_value)
	sql = staticmethod(db_sql)
	exists = staticmethod(db_exists)
	get_list = staticmethod(get_list)
	get_all = staticmethod(get_all)
	db_type = "mariadb"


def get_doc(doctype, name=None, **kwargs):
	# frappe/model/document.py get_doc_permission_check: no check unless asked.
	if isinstance(doctype, dict):
		data = doctype
		cls = CONTROLLERS.get(data.get("doctype"), Document)
		return cls(copy.deepcopy(data))
	if name not in STORE.records.get(doctype, {}):
		raise DoesNotExistError(f"{doctype} {name} not found")
	data = copy.deepcopy(STORE.records[doctype][name])
	data["doctype"] = doctype
	data["name"] = name
	cls = CONTROLLERS.get(doctype, Document)
	return cls(data)


def get_cached_doc(*args, **kwargs):
	return get_doc(*args, **kwargs)


def get_single(doctype):
	return get_doc(doctype, doctype)


def new_doc(doctype, **kwargs):
	cls = CONTROLLERS.get(doctype, Document)
	doc = cls({"doctype": doctype})
	doc.doctype = doctype
	doc.__dict__["__islocal"] = 1
	for key, value in kwargs.items():
		setattr(doc, key, value)
	return doc


def get_newargs(fn, kwargs):
	# frappe/__init__.py get_newargs, including the ignore_permissions pop.
	parameters = inspect.signature(fn).parameters
	has_var_kw = any(param.kind == inspect.Parameter.VAR_KEYWORD for param in parameters.values())
	if has_var_kw:
		newargs = dict(kwargs)
	else:
		newargs = {key: value for key, value in kwargs.items() if key in parameters}
	newargs.pop("ignore_permissions", None)
	newargs.pop("flags", None)
	return newargs


def call(fn, *args, **kwargs):
	if isinstance(fn, str):
		raise PermissionError(fn)
	return fn(*args, **get_newargs(fn, kwargs))


def dispatch(method, user, form):
	"""frappe.handler.execute_cmd for a logged-in RPC call."""
	session["user"] = user
	frappe.form_dict = dict(form)
	is_whitelisted(method)
	return call(method, **frappe.form_dict)


class ChildDoc:
	def __init__(self, data=None):
		for key, value in (data or {}).items():
			setattr(self, key, value)

	def get(self, key, default=None):
		return getattr(self, key, default)


class Document:
	def __init__(self, *args, **kwargs):
		self.flags = _dict()
		self.doctype = None
		self.name = None
		self.__dict__["items"] = []
		self.__dict__["deductions"] = []
		self.__dict__["employees"] = []
		data = {}
		if args and isinstance(args[0], dict):
			data = args[0]
		elif args and isinstance(args[0], str):
			self.doctype = args[0]
			if len(args) > 1:
				self.name = args[1]
			return
		data = dict(data)
		data.update(kwargs)
		for key, value in data.items():
			if key == "flags":
				continue
			if key in {"items", "deductions", "employees"} and isinstance(value, list):
				self.__dict__[key] = []
				for row in value:
					self.append(key, row)
			else:
				self.__dict__[key] = value

	def get(self, key, default=None):
		return self.__dict__.get(key, default)

	def set(self, key, value, as_value=False):
		if key in {"items", "deductions", "employees"} and not as_value:
			self.__dict__[key] = []
			if value:
				for row in value:
					self.append(key, row)
			return
		self.__dict__[key] = value

	def append(self, key, value=None, position=-1):
		if value is None:
			value = {}
		child = value if isinstance(value, ChildDoc) else ChildDoc(value)
		table = self.__dict__.setdefault(key, [])
		table.append(child)
		return child

	def is_new(self):
		return bool(self.get("__islocal"))

	def has_permission(self, permtype="read", debug=False, user=None):
		# frappe/model/document.py Document.has_permission
		if self.flags.get("ignore_permissions"):
			return True
		return has_permission(self.doctype, permtype, doc=self, user=user)

	def check_permission(self, permtype="read", permlevel=None):
		if not self.has_permission(permtype):
			raise PermissionError(
				f"You need the '{permtype}' permission on {self.doctype} {self.name or ''}"
			)

	def _run_validate(self):
		if "validate" in type(self).__dict__:
			type(self).validate(self)

	def _autoname(self):
		employee = self.get("employee") or "DOC"
		date_to = self.get("date_to") or self.get("payroll_date") or "x"
		run_type = self.get("run_type") or self.doctype
		return f"{employee}-{date_to}-{run_type}"

	def _persist(self):
		if not self.name:
			self.name = self._autoname()
		saved = {}
		for key, value in self.__dict__.items():
			if key in {"flags"} or key.startswith("_"):
				continue
			if isinstance(value, list):
				saved[key] = []
				for row in value:
					if isinstance(row, ChildDoc):
						saved[key].append(dict(row.__dict__))
					else:
						saved[key].append(copy.deepcopy(row))
			else:
				saved[key] = copy.deepcopy(value) if not isinstance(value, (str, int, float, type(None))) else value
		saved["name"] = self.name
		saved["doctype"] = self.doctype
		STORE.records.setdefault(self.doctype, {})[self.name] = saved
		STORE.writes.append((self.doctype, self.name, saved.get("employee")))

	def insert(self, ignore_permissions=None, **kwargs):
		# frappe/model/document.py insert: flag first, then check_permission("create").
		if ignore_permissions is not None:
			self.flags.ignore_permissions = ignore_permissions
		self.__dict__["__islocal"] = 1
		self.check_permission("create")
		if not self.get("name"):
			self.name = self._autoname()
		self._run_validate()
		self._persist()
		self.__dict__.pop("__islocal", None)
		return self

	def save(self, *args, **kwargs):
		return self._save(*args, **kwargs)

	def _save(self, ignore_permissions=None, ignore_version=None):
		# frappe/model/document.py _save
		if ignore_permissions is not None:
			self.flags.ignore_permissions = ignore_permissions
		if self.get("__islocal") or not self.get("name"):
			return self.insert()
		self.check_permission("write")
		self._run_validate()
		self._persist()
		return self

	def submit(self):
		# frappe/model/document.py submit -> _submit -> save, flags unchanged.
		self.docstatus = 1
		return self.save()


class Store:
	def __init__(self):
		self.records = {}
		self.doctypes = set()
		self.writes = []
		self.hrms = False

	def reset(self, hrms=False):
		self.hrms = hrms
		self.writes = []
		self.doctypes = {
			"Employee",
			"Payroll Voucher",
			"Payroll Settings",
			"Time In",
			"Time Out",
			"Manual Payroll Entry",
			"Manual Attendance",
			"Cash Advance",
			"Incentive Scheme",
			"Official Business",
			"Leave",
			"Overtime",
			"Payroll Entry",
		}
		settings = {
			"doctype": "Payroll Settings",
			"name": "Payroll Settings",
			"enable_13th_month": 1,
			"include_special_in_13th_month_base": 0,
			"thirteenth_month_income_items": [],
			"income_tax_enabled": 0,
			"tax_base_income_items": [],
			"time_rounding_minutes": 0,
			"time_minimum_paid_hours": 0,
			"default_ot_multiplier": 1.25,
			"unpaid_break_minutes_per_day": 0,
			"unpaid_break_apply_after_hours": 0,
			"apply_rest_day_sunday": 0,
			"rest_day_rate": 0,
			"enable_night_differential": 0,
			"night_differential_multiplier": 0,
		}
		self.records = {
			"Payroll Settings": {"Payroll Settings": settings},
			"Employee": {},
			"Time In": {},
			"Time Out": {},
			"Payroll Voucher": {},
			"Salary Slip": {},
			"Additional Salary": {},
			"Salary Structure Assignment": {},
			"Salary Structure": {},
			"Payroll Entry": {},
			"PH Payroll Settings": {},
		}
		for name, employee_name in ((EMP_A, "Ada"), (EMP_B, "Bea"), (EMP_LEFT, "Left")):
			self.records["Employee"][name] = {
				"name": name,
				"employee_name": employee_name,
				"status": "Active" if name != EMP_LEFT else "Left",
				"reporting_branch": BRANCH,
				"company": COMPANY,
				"basic_hours": 8,
				"hourly_rate": 100,
				"allow_incentive": 0,
				"hdmf_contribution": 0,
				"sss_contribution": 0,
				"phic_contribution": 0,
			}
			self.records["Time In"][f"IN-{name}"] = {
				"name": f"IN-{name}",
				"employee": name,
				"date": DATE_FROM,
				"time": f"{DATE_FROM} 08:00:00",
				"branch": BRANCH,
			}
			self.records["Time Out"][f"OUT-{name}"] = {
				"name": f"OUT-{name}",
				"employee": name,
				"date": DATE_FROM,
				"time": f"{DATE_FROM} 16:00:00",
				"branch": BRANCH,
			}
		if hrms:
			self.doctypes.update(
				{
					"Salary Slip",
					"Additional Salary",
					"Salary Structure Assignment",
					"Salary Structure",
					"PH Payroll Settings",
				}
			)
			self.records["Salary Structure"]["PH Bimonthly"] = {
				"name": "PH Bimonthly",
				"is_active": "Yes",
				"company": COMPANY,
			}
			self.records["PH Payroll Settings"]["PPS-Acme"] = {
				"name": "PPS-Acme",
				"company": COMPANY,
				"computation_engine": "Frappe HR Salary Slip",
				"freeze_payroll_voucher": 1,
				"thirteenth_month_cap": 90000,
				"default_salary_structure": None,
			}
			self.records["Payroll Entry"]["PE-1"] = {
				"name": "PE-1",
				"company": COMPANY,
				"start_date": DATE_FROM,
				"employees": [{"employee": EMP_A}, {"employee": EMP_B}],
			}
		frappe.flags.clear()
		session["user"] = "Guest"
		defaults_mod.company = COMPANY if hrms else None

	def voucher_employees(self):
		return [row.get("employee") for row in self.records["Payroll Voucher"].values()]

	def names(self, doctype):
		return {
			row.get("employee"): row
			for row in self.records.get(doctype, {}).values()
		}

	def snapshot(self):
		interesting = (
			"Payroll Voucher",
			"Salary Slip",
			"Additional Salary",
			"Salary Structure Assignment",
		)
		shot = {}
		for doctype in interesting:
			shot[doctype] = sorted(
				(row.get("employee"), row.get("net_pay"), row.get("amount"), row.get("docstatus"))
				for row in self.records.get(doctype, {}).values()
			)
		shot["writes"] = list(self.writes)
		return shot


STORE = Store()
session = _dict(user="Guest")


class _Defaults:
	company = None

	@staticmethod
	def get_user_default(key):
		if key == "Company":
			return defaults_mod.company
		return None


defaults_mod = _Defaults()
frappe = types.ModuleType("frappe")
frappe_model = types.ModuleType("frappe.model")
frappe_model_document = types.ModuleType("frappe.model.document")
frappe_utils = types.ModuleType("frappe.utils")
frappe_defaults = types.ModuleType("frappe.defaults")

frappe_model_document.Document = Document
frappe_utils.cint = cint
frappe_utils.flt = flt
frappe_utils.getdate = getdate
frappe_utils.get_datetime = get_datetime
frappe_utils.time_diff_in_hours = time_diff_in_hours
frappe_utils.now_datetime = now_datetime
frappe_utils.add_days = add_days
frappe_utils.get_first_day = get_first_day
frappe_utils.get_last_day = get_last_day
frappe_utils.fmt_money = fmt_money
frappe_defaults.get_user_default = defaults_mod.get_user_default

frappe.model = frappe_model
frappe.utils = frappe_utils
frappe.defaults = frappe_defaults
frappe.whitelist = whitelist
frappe._ = _translate
frappe.PermissionError = PermissionError
frappe.ValidationError = ValidationError
frappe.DoesNotExistError = DoesNotExistError
frappe.throw = throw
frappe.msgprint = lambda *args, **kwargs: None
frappe.log_error = lambda *args, **kwargs: None
frappe.flags = _dict()
frappe.session = session
frappe.local = types.SimpleNamespace(session=session, flags=frappe.flags)
frappe.form_dict = {}
frappe.db = DB()
frappe.get_all = get_all
frappe.get_list = get_list
frappe.get_value = get_value
frappe.get_doc = get_doc
frappe.get_cached_doc = get_cached_doc
frappe.get_single = get_single
frappe.new_doc = new_doc
frappe.has_permission = has_permission
frappe.get_roles = get_roles
frappe.call = call
frappe._dict = _dict
frappe.cint = cint
frappe.generate_hash = lambda length=10: "hash"

sys.modules["frappe"] = frappe
sys.modules["frappe.model"] = frappe_model
sys.modules["frappe.model.document"] = frappe_model_document
sys.modules["frappe.utils"] = frappe_utils
sys.modules["frappe.defaults"] = frappe_defaults

from phpayroll.ph_payroll.doctype.payroll_voucher import payroll_voucher as voucher_mod
from phpayroll.ph_payroll import payroll_run as payroll_run_mod
from phpayroll.ph_payroll import thirteenth_month as thirteenth_mod

CONTROLLERS["Payroll Voucher"] = voucher_mod.PayrollVoucher


def _form(**kwargs):
	# A real /api/method request also carries cmd. ignore_permissions in the
	# form is stripped by frappe.call and must not authorize the call.
	payload = {"cmd": "run", "ignore_permissions": "1"}
	payload.update(kwargs)
	return payload


class PayrollRunAuthorizationTests(unittest.TestCase):
	def setUp(self):
		STORE.reset(hrms=False)

	def _refused(self, method, user, **form):
		before = STORE.snapshot()
		with self.assertRaises(PermissionError):
			dispatch(method, user, _form(**form))
		self.assertEqual(STORE.snapshot(), before)

	def test_signed_in_employee_cannot_preview_other_pay(self):
		self._refused(
			voucher_mod.preview_payroll,
			EMPLOYEE_USER,
			date_from=DATE_FROM,
			date_to=DATE_TO,
			branch=BRANCH,
		)

	def test_signed_in_employee_cannot_run_payroll(self):
		self._refused(
			voucher_mod.run_payroll,
			EMPLOYEE_USER,
			date_from=DATE_FROM,
			date_to=DATE_TO,
			branch=BRANCH,
			dry_run="0",
		)
		self.assertEqual(STORE.voucher_employees(), [])

	def test_signed_in_employee_cannot_preview_through_dry_run(self):
		self._refused(
			voucher_mod.run_payroll,
			EMPLOYEE_USER,
			date_from=DATE_FROM,
			date_to=DATE_TO,
			branch=BRANCH,
			dry_run="1",
		)

	def test_signed_in_employee_cannot_run_13th_month(self):
		self._refused(
			voucher_mod.run_13th_month,
			EMPLOYEE_USER,
			date_from=DATE_FROM,
			date_to=DATE_TO,
			branch=BRANCH,
		)
		self.assertEqual(STORE.voucher_employees(), [])

	def test_payroll_staff_without_create_cannot_preview_or_run(self):
		# Payroll Staff may read and write vouchers but cannot create them.
		self._refused(
			voucher_mod.preview_payroll,
			PAYROLL_STAFF_USER,
			date_from=DATE_FROM,
			date_to=DATE_TO,
			branch=BRANCH,
		)
		self._refused(
			voucher_mod.run_payroll,
			PAYROLL_STAFF_USER,
			date_from=DATE_FROM,
			date_to=DATE_TO,
			branch=BRANCH,
			dry_run="0",
		)
		self._refused(
			voucher_mod.run_13th_month,
			PAYROLL_STAFF_USER,
			date_from=DATE_FROM,
			date_to=DATE_TO,
			branch=BRANCH,
		)

	def test_signed_in_employee_cannot_recompute_voucher(self):
		STORE.records["Payroll Voucher"]["EMP-A-V"] = {
			"name": "EMP-A-V",
			"employee": EMP_A,
			"employee_name": "Ada",
			"date_from": DATE_FROM,
			"date_to": DATE_TO,
			"branch": BRANCH,
			"run_type": "Regular",
			"net_pay": 1,
			"docstatus": 0,
			"items": [],
			"deductions": [],
		}
		self._refused(voucher_mod.recompute_payroll_voucher, EMPLOYEE_USER, voucher_name="EMP-A-V")
		self.assertEqual(STORE.records["Payroll Voucher"]["EMP-A-V"]["net_pay"], 1)

	def test_signed_in_employee_cannot_populate_deductions(self):
		STORE.records["Payroll Voucher"]["EMP-B-V"] = {
			"name": "EMP-B-V",
			"employee": EMP_B,
			"date_from": DATE_FROM,
			"date_to": DATE_TO,
			"branch": BRANCH,
			"run_type": "Regular",
			"net_pay": 1,
			"docstatus": 0,
			"items": [],
			"deductions": [],
		}
		self._refused(voucher_mod.test_populate_deductions, EMPLOYEE_USER, voucher_name="EMP-B-V")
		self.assertEqual(STORE.records["Payroll Voucher"]["EMP-B-V"]["net_pay"], 1)

	def test_preview_returns_only_the_employee_that_was_authorized(self):
		rows = dispatch(
			voucher_mod.preview_payroll,
			LIMITED_MANAGER,
			_form(date_from=DATE_FROM, date_to=DATE_TO, branch=BRANCH),
		)
		employees = [row["employee"] for row in rows]
		self.assertIn(EMP_A, employees)
		self.assertNotIn(EMP_B, employees)
		self.assertNotIn(EMP_LEFT, employees)
		ada = next(row for row in rows if row["employee"] == EMP_A)
		self.assertAlmostEqual(ada["net_pay"], 800.0, places=2)
		self.assertAlmostEqual(ada["total_basic_pay"], 800.0, places=2)
		self.assertEqual(STORE.voucher_employees(), [])

	def test_run_saves_only_the_employee_that_was_authorized(self):
		try:
			dispatch(
				voucher_mod.run_payroll,
				LIMITED_MANAGER,
				_form(date_from=DATE_FROM, date_to=DATE_TO, branch=BRANCH, dry_run="0"),
			)
		except PermissionError:
			pass
		saved = STORE.voucher_employees()
		self.assertIn(EMP_A, saved)
		self.assertNotIn(EMP_B, saved)
		ada = next(row for row in STORE.records["Payroll Voucher"].values() if row["employee"] == EMP_A)
		self.assertAlmostEqual(ada["net_pay"], 800.0, places=2)

	def test_13th_month_saves_only_the_employee_that_was_authorized(self):
		try:
			dispatch(
				voucher_mod.run_13th_month,
				LIMITED_MANAGER,
				_form(date_from="2026-01-01", date_to="2026-12-31", branch=BRANCH),
			)
		except PermissionError:
			pass
		saved = [
			row for row in STORE.records["Payroll Voucher"].values() if row.get("run_type") == "13th Month"
		]
		employees = [row["employee"] for row in saved]
		self.assertIn(EMP_A, employees)
		self.assertNotIn(EMP_B, employees)
		self.assertAlmostEqual(saved[0]["net_pay"], 1000.0, places=2)

	def test_recompute_does_not_change_an_employee_the_caller_cannot_read(self):
		STORE.records["Payroll Voucher"]["EMP-B-V"] = {
			"name": "EMP-B-V",
			"employee": EMP_B,
			"date_from": DATE_FROM,
			"date_to": DATE_TO,
			"branch": BRANCH,
			"run_type": "Regular",
			"net_pay": 1,
			"docstatus": 0,
			"items": [],
			"deductions": [],
		}
		before = STORE.snapshot()
		with self.assertRaises(PermissionError):
			dispatch(voucher_mod.recompute_payroll_voucher, LIMITED_MANAGER, _form(voucher_name="EMP-B-V"))
		self.assertEqual(STORE.snapshot(), before)
		self.assertEqual(STORE.records["Payroll Voucher"]["EMP-B-V"]["net_pay"], 1)

	def test_authorized_manager_preview_returns_computed_pay(self):
		rows = dispatch(
			voucher_mod.preview_payroll,
			PAYROLL_MANAGER,
			_form(date_from=DATE_FROM, date_to=DATE_TO, branch=BRANCH),
		)
		by_employee = {row["employee"]: row for row in rows}
		self.assertEqual(set(by_employee), {EMP_A, EMP_B})
		for row in by_employee.values():
			self.assertAlmostEqual(row["net_pay"], 800.0, places=2)
			self.assertAlmostEqual(row["total_basic_pay"], 800.0, places=2)
			self.assertEqual(row["tax"], 0)
		self.assertEqual(STORE.voucher_employees(), [])

	def test_authorized_manager_run_saves_drafts(self):
		dispatch(
			voucher_mod.run_payroll,
			PAYROLL_MANAGER,
			_form(date_from=DATE_FROM, date_to=DATE_TO, branch=BRANCH, dry_run="0"),
		)
		saved = STORE.names("Payroll Voucher")
		self.assertEqual(set(saved), {EMP_A, EMP_B})
		for row in saved.values():
			self.assertAlmostEqual(row["net_pay"], 800.0, places=2)
			self.assertEqual(row.get("docstatus") or 0, 0)

	def test_authorized_manager_dry_run_does_not_save(self):
		rows = dispatch(
			voucher_mod.run_payroll,
			PAYROLL_MANAGER,
			_form(date_from=DATE_FROM, date_to=DATE_TO, branch=BRANCH, dry_run="1"),
		)
		self.assertEqual({row["employee"] for row in rows}, {EMP_A, EMP_B})
		self.assertEqual(STORE.voucher_employees(), [])


class HrmsPayrollRunAuthorizationTests(unittest.TestCase):
	def setUp(self):
		STORE.reset(hrms=True)

	def test_signed_in_employee_cannot_prepare_salary_slips(self):
		before = STORE.snapshot()
		with self.assertRaises(PermissionError):
			dispatch(
				payroll_run_mod.prepare_salary_slips,
				EMPLOYEE_USER,
				_form(date_from=DATE_FROM, date_to=DATE_TO, branch=BRANCH, company=COMPANY),
			)
		self.assertEqual(STORE.snapshot(), before)

	def test_prepare_salary_slips_skips_unreadable_employee(self):
		try:
			dispatch(
				payroll_run_mod.prepare_salary_slips,
				LIMITED_MANAGER,
				_form(date_from=DATE_FROM, date_to=DATE_TO, branch=BRANCH, company=COMPANY),
			)
		except PermissionError:
			pass
		created = STORE.names("Salary Slip")
		self.assertIn(EMP_A, created)
		self.assertNotIn(EMP_B, created)

	def test_signed_in_employee_cannot_prepare_payroll_entry(self):
		before = STORE.snapshot()
		with self.assertRaises(PermissionError):
			dispatch(payroll_run_mod.prepare_payroll_entry, EMPLOYEE_USER, _form(payroll_entry="PE-1"))
		self.assertEqual(STORE.snapshot(), before)

	def test_prepare_payroll_entry_skips_unreadable_employee(self):
		try:
			dispatch(payroll_run_mod.prepare_payroll_entry, LIMITED_MANAGER, _form(payroll_entry="PE-1"))
		except PermissionError:
			pass
		created = STORE.names("Salary Structure Assignment")
		self.assertIn(EMP_A, created)
		self.assertNotIn(EMP_B, created)

	def test_signed_in_employee_cannot_generate_thirteenth_month(self):
		for employee in (EMP_A, EMP_B):
			STORE.records["Payroll Voucher"][f"PRIOR-{employee}"] = {
				"name": f"PRIOR-{employee}",
				"employee": employee,
				"date_from": "2026-06-01",
				"date_to": "2026-06-15",
				"branch": BRANCH,
				"run_type": "Regular",
				"total_basic_pay": 12000,
				"docstatus": 1,
			}
		before_extra = len(STORE.records["Additional Salary"])
		with self.assertRaises(PermissionError):
			dispatch(
				thirteenth_mod.generate_thirteenth_month,
				EMPLOYEE_USER,
				_form(year="2026", company=COMPANY, branch=BRANCH),
			)
		self.assertEqual(len(STORE.records["Additional Salary"]), before_extra)

	def test_generate_thirteenth_month_skips_unreadable_employee(self):
		for employee in (EMP_A, EMP_B):
			STORE.records["Payroll Voucher"][f"PRIOR-{employee}"] = {
				"name": f"PRIOR-{employee}",
				"employee": employee,
				"date_from": "2026-06-01",
				"date_to": "2026-06-15",
				"branch": BRANCH,
				"run_type": "Regular",
				"total_basic_pay": 12000,
				"docstatus": 1,
			}
		try:
			dispatch(
				thirteenth_mod.generate_thirteenth_month,
				LIMITED_MANAGER,
				_form(year="2026", company=COMPANY, branch=BRANCH),
			)
		except PermissionError:
			pass
		created = STORE.names("Additional Salary")
		self.assertIn(EMP_A, created)
		self.assertNotIn(EMP_B, created)
		self.assertAlmostEqual(created[EMP_A]["amount"], 1000.0, places=2)


if __name__ == "__main__":
	unittest.main()
