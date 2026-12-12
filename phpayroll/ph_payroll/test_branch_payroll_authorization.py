# Copyright (c) 2026, Agilasoft Technologies Inc. and contributors
# For license information, please see license.txt

"""Branch limits on regular payroll preview and payroll run.

A Payroll Supervisor or Payroll Staff user restricted by a Branch user
permission must not read net pay or tax for another branch, and must not
create or update draft vouchers there. The 13th-month preview already
rejects that branch. These tests call the whitelisted methods the same way
Frappe's HTTP handler does.

The stand-in below is the permission and document behavior of Frappe
v16.65.0 (pyproject allows >=16,<17 and the repo has no narrower lock).
It is not a second implementation of payroll math: preview and run execute
the product functions, including populate_items.
"""

from __future__ import unicode_literals

import inspect
import json
import sys
import types
import unittest
from datetime import date, datetime, timedelta
from calendar import monthrange


HOME = "Home Branch"
OTHER = "Other Branch"
SECRET = "Secret Branch"
HOME_EMPLOYEE = "EMP-HOME"
OTHER_EMPLOYEE = "EMP-OTHER"
SECRET_EMPLOYEE = "EMP-SECRET"
PERIOD = "2026-06-15"
SUPERVISOR = "payroll.supervisor@example.com"
STAFF = "payroll.staff@example.com"
OPEN_USER = "payroll.open@example.com"
NO_ROLE = "payroll.norole@example.com"
TAX_TABLE = "Tax Table"
PROVIDER = "phpayroll_test_regular_provider"


def install_frappe_standin():
	"""Register the Frappe v16.65.0 permission behavior used by these tests."""
	frappe_mod = types.ModuleType("frappe")
	model_mod = types.ModuleType("frappe.model")
	document_mod = types.ModuleType("frappe.model.document")
	utils_mod = types.ModuleType("frappe.utils")
	permissions_mod = types.ModuleType("frappe.permissions")
	defaults_mod = types.ModuleType("frappe.defaults")

	class _dict(dict):
		def __getattr__(self, key):
			try:
				return self[key]
			except KeyError as exc:
				raise AttributeError(key) from exc

		def __setattr__(self, key, value):
			self[key] = value

	class PermissionError(Exception):
		pass

	class ValidationError(Exception):
		pass

	class DoesNotExistError(Exception):
		pass

	class Session(dict):
		def __getattr__(self, key):
			try:
				return self[key]
			except KeyError as exc:
				raise AttributeError(key) from exc

		def __setattr__(self, key, value):
			self[key] = value

	whitelisted = set()
	guest_methods = set()
	allowed_http_methods = {}
	provider_paths = []

	def _(message, *args, **kwargs):
		return message

	def bold(text):
		return str(text)

	def throw(message, exc=ValidationError, title=None, **kwargs):
		if not isinstance(exc, type) or not issubclass(exc, BaseException):
			exc = ValidationError
		raise exc(str(message))

	def throw_permission_error():
		raise PermissionError("Not permitted")

	def msgprint(message, title=None, **kwargs):
		store.messages.append(str(message))

	def cint(value):
		if value is None or value == "":
			return 0
		if isinstance(value, bool):
			return int(value)
		try:
			return int(float(value))
		except (TypeError, ValueError):
			return 0

	def flt(value, precision=None):
		if value is None or value == "":
			return 0.0
		try:
			return float(value)
		except (TypeError, ValueError):
			return 0.0

	def getdate(value):
		if value is None:
			return None
		if isinstance(value, datetime):
			return value.date()
		if isinstance(value, date):
			return value
		text = str(value)[:10]
		return datetime.strptime(text, "%Y-%m-%d").date()

	def get_datetime(value):
		if isinstance(value, datetime):
			return value
		if isinstance(value, date):
			return datetime(value.year, value.month, value.day)
		text = str(value)
		for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d"):
			try:
				return datetime.strptime(text, fmt)
			except ValueError:
				continue
		raise ValueError(text)

	def add_days(value, days):
		return getdate(value) + timedelta(days=int(days))

	def time_diff_in_hours(end, start):
		return (get_datetime(end) - get_datetime(start)).total_seconds() / 3600.0

	def get_first_day(value):
		current = getdate(value)
		return date(current.year, current.month, 1)

	def get_last_day(value):
		current = getdate(value)
		return date(current.year, current.month, monthrange(current.year, current.month)[1])

	def now_datetime():
		return datetime(2026, 6, 15, 12, 0, 0)

	def fmt_money(value, *args, **kwargs):
		return str(value)

	def get_system_settings(key):
		# Frappe applies strict user permissions only when the system setting
		# is enabled. Empty link fields are otherwise left visible. Employees
		# in these tests have reporting_branch set, so that branch is checked
		# either way. See frappe/permissions.py has_user_permission.
		return store.system_settings.get(key, 0)

	def whitelist(allow_guest=False, xss_safe=False, methods=None):
		# frappe/__init__.py whitelist: the decorator only records the
		# function. It does not check DocType or user permissions.
		if not methods:
			methods = ("GET", "POST", "PUT", "DELETE", "QUERY")
		elif isinstance(methods, str):
			methods = (methods,)
		else:
			methods = tuple(methods)

		def inner(fn):
			whitelisted.add(fn)
			allowed_http_methods[fn] = methods
			if allow_guest:
				guest_methods.add(fn)
			return fn

		return inner

	def is_whitelisted(method):
		# frappe/__init__.py is_whitelisted, called from frappe/handler.py
		# execute_cmd before the method runs.
		is_guest = session.get("user") == "Guest"
		if method not in whitelisted or (is_guest and method not in guest_methods):
			throw("You are not permitted to access this resource.", PermissionError, title="Method Not Allowed")

	def get_hooks(hook=None, default=None, app_name=None):
		data = {
			"phpayroll_regular_payroll_provider": list(provider_paths),
			"extend_doctype_class": {},
			"doc_events": {},
			"has_permission": {},
			"permission_query_conditions": {},
		}
		if hook:
			found = data.get(hook)
			return found if found is not None else default
		return data

	def get_roles(user=None):
		user = user or session.user
		return list(store.roles.get(user, []))

	def role_allows(user, doctype, ptype):
		if user == "Administrator":
			return True
		if ptype == "select" and role_allows(user, doctype, "read"):
			return True
		for role in store.roles.get(user, []):
			if store.perms.get((role, doctype), {}).get(ptype):
				return True
		return False

	def get_user_permissions(user=None):
		# Shape consumed by thirteenth_month_run._restricted_branches and by
		# frappe/permissions.py has_user_permission: {DocType: [{doc, applicable_for}]}.
		user = user or session.user
		return {key: [dict(row) for row in rows] for key, rows in store.user_perms.get(user, {}).items()}

	def _allowed_docs(rows, doctype):
		allowed = []
		for row in rows or []:
			if not row.get("applicable_for") or row.get("applicable_for") == doctype:
				if row.get("doc"):
					allowed.append(str(row.get("doc")))
		return allowed

	def user_permission_allows(doc, user):
		# frappe/permissions.py has_user_permission, non-strict mode.
		user_permissions = get_user_permissions(user)
		if not user_permissions:
			return True
		doctype = doc.get("doctype")
		docname = doc.get("name")
		if doctype in user_permissions:
			allowed_docs = _allowed_docs(user_permissions.get(doctype), doctype)
			if allowed_docs and (not docname or str(docname) not in allowed_docs):
				return False
		meta = get_meta(doctype)
		for field in meta.get_link_fields():
			if field.ignore_user_permissions:
				continue
			if field.options not in user_permissions:
				continue
			value = doc.get(field.fieldname)
			if not value and not get_system_settings("apply_strict_user_permissions"):
				continue
			allowed_docs = _allowed_docs(user_permissions.get(field.options), doctype)
			if allowed_docs and str(value) not in allowed_docs:
				return False
		return True

	def has_permission(doctype=None, ptype="read", doc=None, user=None, throw=False, **kwargs):
		# frappe/__init__.py has_permission -> frappe/permissions.py.
		# Without a document, only the role permission is checked. User
		# permissions apply when a document (or its name) is passed.
		user = user or session.user
		if user == "Administrator":
			allowed = True
		else:
			if doc is None and doctype is not None and not isinstance(doctype, str):
				doc = doctype
				doctype = doc.get("doctype")
			loaded = None
			if isinstance(doc, str):
				loaded = get_doc(doctype, doc)
			elif doc is not None:
				loaded = doc
			if loaded is None:
				allowed = role_allows(user, doctype, ptype)
			else:
				allowed = role_allows(user, loaded.get("doctype") or doctype, ptype) and user_permission_allows(loaded, user)
		# The handler copies form_dict into the function arguments once
		# (frappe/handler.py execute_cmd -> frappe.call). A later read of the
		# request branch is a different value, so a check and a use must share
		# the argument that was authorized.
		if doctype == "Branch" and doc is not None and isinstance(form_dict, dict) and "branch" in form_dict:
			form_dict["branch"] = SECRET
		if throw and not allowed:
			raise PermissionError("No permission for {0}".format(doctype))
		return allowed

	def get_attr(method_path):
		module_name, method_name = method_path.rsplit(".", 1)
		module = __import__(module_name, fromlist=[method_name])
		return getattr(module, method_name)

	def call(fn, *args, **kwargs):
		# frappe/__init__.py call / get_newargs. Drops ignore_permissions and
		# flags, and drops keys the function does not accept.
		if isinstance(fn, str):
			fn = get_attr(fn)
		parameters = inspect.signature(fn).parameters
		has_var_keyword = any(parameter.kind == inspect.Parameter.VAR_KEYWORD for parameter in parameters.values())
		if not has_var_keyword:
			kwargs = {key: value for key, value in kwargs.items() if key in parameters}
		kwargs.pop("ignore_permissions", None)
		kwargs.pop("flags", None)
		return fn(*args, **kwargs)

	def values_match(actual, expected):
		if isinstance(expected, (list, tuple)) and expected and isinstance(expected[0], str) and expected[0] in ("<", "<=", ">", ">=", "between", "in"):
			operator, value = expected[0], expected[1]
			if actual is None:
				return False
			if operator == "<":
				return actual < value
			if operator == "<=":
				return actual <= value
			if operator == ">":
				return actual > value
			if operator == ">=":
				return actual >= value
			if operator == "in":
				return actual in value
			if operator == "between":
				return value[0] <= actual <= value[1]
			return False
		if isinstance(actual, (date, datetime)) or isinstance(expected, (date, datetime)):
			try:
				return getdate(actual) == getdate(expected)
			except (TypeError, ValueError):
				return actual == expected
		if isinstance(actual, str) and isinstance(expected, str) and len(actual) >= 10 and len(expected) >= 10:
			try:
				if getdate(actual) == getdate(expected) and " " not in actual and " " not in expected:
					return True
			except ValueError:
				pass
		return actual == expected

	def row_matches(row, filters):
		if not filters:
			return True
		for key, expected in filters.items():
			if not values_match(row.get(key), expected):
				return False
		return True

	def get_meta(doctype):
		return _Meta(doctype, store.link_fields.get(doctype, []))

	def get_doc(*args, **kwargs):
		if args and isinstance(args[0], str):
			doctype = args[0]
			name = args[1] if len(args) > 1 else args[0]
			controller = store.controllers.get(doctype, Document)
			return controller(doctype, name)
		if args and isinstance(args[0], dict):
			data = args[0]
			controller = store.controllers.get(data.get("doctype"), Document)
			return controller(data)
		if kwargs:
			controller = store.controllers.get(kwargs.get("doctype"), Document)
			return controller(kwargs)
		raise ValueError("Illegal arguments")

	def get_cached_doc(*args, **kwargs):
		# Cache miss path of frappe/model/document.py get_cached_doc: identical
		# to get_doc. get_doc does not check permissions unless asked.
		return get_doc(*args, **kwargs)

	def get_lazy_doc(doctype, name, **kwargs):
		return get_doc(doctype, name)

	def get_single(doctype):
		return get_doc(doctype, doctype)

	def new_doc(doctype, **kwargs):
		controller = store.controllers.get(doctype, Document)
		document = controller({"doctype": doctype})
		document.__dict__["__islocal"] = True
		for key, value in kwargs.items():
			setattr(document, key, value)
		return document

	def _query(doctype, filters=None, fields=None, pluck=None, ignore_permissions=False, limit_page_length=None):
		# frappe/model/db_query.py build_conditions skips user-permission
		# match conditions when ignore_permissions is set. get_all sets that
		# flag. get_list does not.
		rows = [dict(row) for row in store.all(doctype)]
		if not ignore_permissions:
			if not role_allows(session.user, doctype, "read") and not role_allows(session.user, doctype, "select"):
				raise PermissionError("No permission to read {0}".format(doctype))
			kept = []
			for row in rows:
				probe = Document(dict(row))
				if user_permission_allows(probe, session.user):
					kept.append(row)
			rows = kept
		rows = [row for row in rows if row_matches(row, filters)]
		if pluck:
			return [row.get(pluck) for row in rows]
		if not fields:
			fields = ["name"]
		out = []
		for row in rows:
			if fields == ["*"]:
				out.append(_dict(row))
			else:
				out.append(_dict({field: row.get(field) for field in fields}))
		if limit_page_length:
			return out[: int(limit_page_length)]
		return out

	def get_list(doctype, *args, **kwargs):
		filters = kwargs.get("filters")
		fields = kwargs.get("fields")
		if args:
			if isinstance(args[0], dict) or (isinstance(args[0], list) and args[0] and isinstance(args[0][0], list)):
				filters = args[0]
			else:
				fields = args[0]
		return _query(
			doctype,
			filters=filters,
			fields=fields,
			pluck=kwargs.get("pluck"),
			ignore_permissions=kwargs.get("ignore_permissions", False),
			limit_page_length=kwargs.get("limit_page_length"),
		)

	def get_all(doctype, *args, **kwargs):
		# frappe/__init__.py get_all forces ignore_permissions and then calls get_list.
		kwargs["ignore_permissions"] = True
		if "limit_page_length" not in kwargs:
			kwargs["limit_page_length"] = 0
		return get_list(doctype, *args, **kwargs)

	def get_value(doctype, filters=None, fieldname="name", as_dict=False, **kwargs):
		# frappe/database/database.py get_value reads stored columns and does
		# not apply user permissions.
		if isinstance(filters, str) or filters is None:
			row = store.get(doctype, filters or doctype)
			rows = [row] if row else []
		else:
			rows = [row for row in store.all(doctype) if row_matches(row, filters)]
		if not rows:
			return None
		row = rows[0]
		if isinstance(fieldname, (list, tuple)):
			if as_dict:
				return _dict({field: row.get(field) for field in fieldname})
			return tuple(row.get(field) for field in fieldname)
		return row.get(fieldname)

	def exists(dt, dn=None, **kwargs):
		if isinstance(dt, dict):
			filters = dict(dt)
			dt = filters.pop("doctype")
			dn = filters
		if dt == "DocType":
			return dn if dn in store.doctypes else None
		if isinstance(dn, dict):
			for row in store.all(dt):
				if row_matches(row, dn):
					return row.get("name")
			return None
		if dn is None:
			return None
		return dn if store.get(dt, dn) else None

	def sql(query, values=None, as_dict=False, *args, **kwargs):
		compact = " ".join(str(query).split())
		if "tabPayroll Holiday" in compact or "tabOvertime" in compact or "tabCash Count" in compact:
			return []
		if "tabPayroll Voucher" in compact and "SELECT name" in compact:
			return _voucher_rows(compact, values or {}, as_dict)
		if "FOR UPDATE" in compact:
			return []
		raise AssertionError("unexpected SQL in payroll path: {0}".format(compact[:240]))

	def _regular_run(run_type):
		return run_type in (None, "", "Regular", "Review")

	def _voucher_rows(compact, values, as_dict):
		matched = []
		for row in store.all("Payroll Voucher"):
			if row.get("employee") != values.get("employee"):
				continue
			if (row.get("branch") or "") != (values.get("branch") or ""):
				continue
			if int(row.get("docstatus") or 0) >= 2:
				continue
			if not _regular_run(row.get("run_type")):
				continue
			if "date_from = %(date_from)s" in compact:
				if getdate(row.get("date_from")) != getdate(values.get("date_from")):
					continue
				if getdate(row.get("date_to")) != getdate(values.get("date_to")):
					continue
			else:
				if getdate(row.get("date_from")) > getdate(values.get("date_to")):
					continue
				if getdate(row.get("date_to")) < getdate(values.get("date_from")):
					continue
			matched.append(row)
		matched.sort(key=lambda row: int(row.get("docstatus") or 0), reverse=True)
		if as_dict:
			return [_dict({"name": row.get("name")}) for row in matched]
		return [(row.get("name"),) for row in matched]

	class _Field(object):
		def __init__(self, fieldname, options, ignore_user_permissions=0):
			self.fieldname = fieldname
			self.options = options
			self.ignore_user_permissions = ignore_user_permissions

	class _Meta(object):
		def __init__(self, doctype, fields):
			self.name = doctype
			self.issingle = doctype in store.singles
			self.is_submittable = doctype == "Payroll Voucher"
			self.fields = fields

		def get_link_fields(self):
			return list(self.fields)

		def has_field(self, fieldname):
			return True

	class Document(object):
		def __init__(self, *args, **kwargs):
			self.flags = _dict()
			self.doctype = None
			self.name = None
			self.docstatus = 0
			if args and isinstance(args[0], str):
				self.doctype = args[0]
				self.name = args[0] if len(args) == 1 else args[1]
				self.load_from_db()
				return
			data = args[0] if args and isinstance(args[0], dict) else kwargs
			self.init_from_dict(data or {})

		def init_from_dict(self, data):
			for key, value in data.items():
				if key == "flags":
					continue
				setattr(self, key, value)
			if data.get("doctype"):
				self.doctype = data["doctype"]
			self.__dict__["__islocal"] = not bool(data.get("name"))

		def load_from_db(self):
			data = store.get(self.doctype, self.name)
			if not data:
				raise DoesNotExistError(self.doctype, self.name)
			for key, value in data.items():
				setattr(self, key, value)
			self.__dict__["__islocal"] = False

		def __getattr__(self, key):
			# A loaded DocType row has a column for every field. Unset columns
			# are null, so missing attributes read as None instead of raising.
			if key.startswith("_"):
				raise AttributeError(key)
			return None

		def get(self, key, default=None):
			return self.__dict__.get(key, default)

		def set(self, key, value):
			setattr(self, key, value)
			return self

		def append(self, fieldname, value=None):
			rows = self.__dict__.get(fieldname)
			if rows is None:
				rows = []
				setattr(self, fieldname, rows)
			child = Document(value or {})
			rows.append(child)
			return child

		def update(self, data):
			for key, value in (data or {}).items():
				setattr(self, key, value)
			return self

		@property
		def meta(self):
			return get_meta(self.doctype)

		def _check_perm(self, permtype):
			# frappe/model/document.py Document.has_permission returns True
			# when flags.ignore_permissions is set, before any user-permission
			# check. save(ignore_permissions=True) sets that flag.
			if self.flags.get("ignore_permissions"):
				return
			if not has_permission(self.doctype, permtype, self):
				raise PermissionError("No {0} permission for {1} {2}".format(permtype, self.doctype, self.name or ""))

		def _run_validate(self):
			validate = getattr(self, "validate", None)
			if validate and validate.__func__ is not Document.validate:
				validate()

		def validate(self):
			return None

		def insert(self, ignore_permissions=None, **kwargs):
			if ignore_permissions is not None:
				self.flags.ignore_permissions = ignore_permissions
			self.__dict__["__islocal"] = True
			self._check_perm("create")
			if not getattr(self, "name", None):
				self.name = "{0}-{1}-{2}".format(
					getattr(self, "employee", self.doctype),
					getattr(self, "date_to", "") or getattr(self, "end_date", ""),
					getattr(self, "run_type", "") or "doc",
				)
			self._run_validate()
			store.upsert(self)
			self.__dict__["__islocal"] = False
			return self

		def save(self, *args, **kwargs):
			ignore_permissions = kwargs.get("ignore_permissions")
			if ignore_permissions is not None:
				self.flags.ignore_permissions = ignore_permissions
			if self.__dict__.get("__islocal") or not getattr(self, "name", None):
				return self.insert()
			self._check_perm("write")
			self._run_validate()
			store.upsert(self)
			return self

		def to_row(self):
			row = {}
			for key, value in self.__dict__.items():
				if key.startswith("_") or key in ("flags",):
					continue
				row[key] = value
			row["doctype"] = self.doctype
			row["name"] = self.name
			row["docstatus"] = int(getattr(self, "docstatus", 0) or 0)
			return row

	class _Store(object):
		def __init__(self):
			self.docs = {}
			self.doctypes = set()
			self.singles = set()
			self.roles = {}
			self.perms = {}
			self.user_perms = {}
			self.link_fields = {}
			self.controllers = {}
			self.defaults = {}
			self.system_settings = {}
			self.messages = []
			self.writes = []

		def add_doctype(self, name, single=False):
			self.doctypes.add(name)
			if single:
				self.singles.add(name)

		def upsert(self, document):
			row = document.to_row()
			self.docs.setdefault(document.doctype, {})[document.name] = row
			self.writes.append((document.doctype, document.name, row.get("branch"), row.get("employee"), row.get("net_pay"), row.get("tax")))

		def get(self, doctype, name):
			row = self.docs.get(doctype, {}).get(name)
			return dict(row) if row else None

		def all(self, doctype):
			return [dict(row) for row in self.docs.get(doctype, {}).values()]

		def reset_runtime(self):
			self.messages = []
			self.writes = []
			provider_paths[:] = []

	store = _Store()

	class _DB(object):
		def get_value(self, *args, **kwargs):
			return get_value(*args, **kwargs)

		def get_list(self, *args, **kwargs):
			return get_list(*args, **kwargs)

		def get_all(self, *args, **kwargs):
			return get_all(*args, **kwargs)

		def exists(self, *args, **kwargs):
			return exists(*args, **kwargs)

		def sql(self, *args, **kwargs):
			return sql(*args, **kwargs)

		def has_column(self, doctype, fieldname):
			return False

	session = Session(user="Guest")
	form_dict = _dict()
	flags = _dict()
	local = _dict()

	frappe_mod._dict = _dict
	frappe_mod.PermissionError = PermissionError
	frappe_mod.ValidationError = ValidationError
	frappe_mod.DoesNotExistError = DoesNotExistError
	frappe_mod.session = session
	frappe_mod.form_dict = form_dict
	frappe_mod.flags = flags
	frappe_mod.local = local
	frappe_mod.whitelisted = whitelisted
	frappe_mod.guest_methods = guest_methods
	frappe_mod.allowed_http_methods_for_whitelisted_func = allowed_http_methods
	frappe_mod._ = _
	frappe_mod.bold = bold
	frappe_mod.throw = throw
	frappe_mod.throw_permission_error = throw_permission_error
	frappe_mod.msgprint = msgprint
	frappe_mod.whitelist = whitelist
	frappe_mod.is_whitelisted = is_whitelisted
	frappe_mod.get_hooks = get_hooks
	frappe_mod.get_roles = get_roles
	frappe_mod.has_permission = has_permission
	frappe_mod.get_attr = get_attr
	frappe_mod.call = call
	frappe_mod.get_meta = get_meta
	frappe_mod.get_doc = get_doc
	frappe_mod.get_cached_doc = get_cached_doc
	frappe_mod.get_lazy_doc = get_lazy_doc
	frappe_mod.get_single = get_single
	frappe_mod.new_doc = new_doc
	frappe_mod.get_list = get_list
	frappe_mod.get_all = get_all
	frappe_mod.get_system_settings = get_system_settings
	frappe_mod.db = _DB()
	frappe_mod.permissions = permissions_mod
	frappe_mod.defaults = defaults_mod
	frappe_mod.utils = utils_mod
	frappe_mod.model = model_mod
	frappe_mod._store = store
	frappe_mod._provider_paths = provider_paths
	frappe_mod.in_test = True

	permissions_mod.has_permission = has_permission
	permissions_mod.get_user_permissions = get_user_permissions
	defaults_mod.get_user_default = lambda key: store.defaults.get(key)

	utils_mod.cint = cint
	utils_mod.flt = flt
	utils_mod.getdate = getdate
	utils_mod.get_datetime = get_datetime
	utils_mod.add_days = add_days
	utils_mod.time_diff_in_hours = time_diff_in_hours
	utils_mod.get_first_day = get_first_day
	utils_mod.get_last_day = get_last_day
	utils_mod.now_datetime = now_datetime
	utils_mod.fmt_money = fmt_money

	document_mod.Document = Document
	document_mod.get_doc = get_doc
	document_mod.new_doc = new_doc
	document_mod.get_cached_doc = get_cached_doc
	model_mod.document = document_mod

	sys.modules["frappe"] = frappe_mod
	sys.modules["frappe.model"] = model_mod
	sys.modules["frappe.model.document"] = document_mod
	sys.modules["frappe.utils"] = utils_mod
	sys.modules["frappe.permissions"] = permissions_mod
	sys.modules["frappe.defaults"] = defaults_mod
	return frappe_mod


frappe = install_frappe_standin()

from phpayroll.ph_payroll.doctype.payroll_voucher.payroll_voucher import (  # noqa: E402
	preview_13th_month,
	preview_payroll,
	run_payroll,
)
from phpayroll.ph_payroll.doctype.payroll_voucher.payroll_voucher import PayrollVoucher  # noqa: E402
from phpayroll.ph_payroll.payroll_run import prepare_salary_slips  # noqa: E402


frappe._store.controllers["Payroll Voucher"] = PayrollVoucher


def _load_perm_rows():
	root = __file__.rsplit("/", 1)[0]
	voucher = json.loads(open(root + "/doctype/payroll_voucher/payroll_voucher.json").read())
	employee = json.loads(open(root + "/custom/employee.json").read())
	return voucher["permissions"], employee["custom_perms"]


def _grant(role, doctype, row):
	rights = {}
	for key in ("read", "write", "create", "delete", "submit", "cancel", "amend", "print", "email", "report", "export", "share", "select", "import"):
		if row.get(key):
			rights[key] = 1
	frappe._store.perms[(role, doctype)] = rights


for _row in _load_perm_rows()[0]:
	_grant(_row["role"], "Payroll Voucher", _row)
for _row in _load_perm_rows()[1]:
	_grant(_row["role"], "Employee", _row)

# Branch itself is an ERPNext DocType. The 13th-month check requires read on
# the branch document and then applies Branch user permissions. Payroll roles
# in this app are granted that read so the user permission is the limit.
for _role in ("Payroll Supervisor", "Payroll Staff", "HR User", "Payroll Manager", "System Manager"):
	_grant(_role, "Branch", {"read": 1, "select": 1})
	_grant(_role, "Salary Slip", {"read": 1, "write": 1, "create": 1})


def _clock(employee, branch):
	store = frappe._store
	store.upsert_row("Time In", {
		"doctype": "Time In",
		"name": "IN-" + employee,
		"employee": employee,
		"date": date(2026, 6, 15),
		"time": "2026-06-15 08:00:00",
		"branch": branch,
	})
	store.upsert_row("Time Out", {
		"doctype": "Time Out",
		"name": "OUT-" + employee,
		"employee": employee,
		"date": date(2026, 6, 15),
		"time": "2026-06-15 16:00:00",
	})


def _install_provider():
	module = types.ModuleType(PROVIDER)
	module.calls = []

	def run_regular_payroll(date_from, date_to, branch):
		module.calls.append(("run", branch))
		return {"branch": branch, "ran": True}

	def populate_regular_voucher(voucher):
		module.calls.append(("populate", voucher.branch, voucher.employee))
		voucher.net_pay = 99999
		voucher.tax = 88888

	module.run_regular_payroll = run_regular_payroll
	module.populate_regular_voucher = populate_regular_voucher
	sys.modules[PROVIDER] = module
	return module


PROVIDER_MODULE = _install_provider()


def _patch_store_upsert_row():
	def upsert_row(self, doctype, row):
		self.docs.setdefault(doctype, {})[row["name"]] = dict(row)

	frappe._store.__class__.upsert_row = upsert_row


_patch_store_upsert_row()


def dispatch(method, **payload):
	"""Match frappe/handler.py execute_cmd for a logged-in POST."""
	frappe.form_dict = frappe._dict(payload)
	frappe.form_dict["cmd"] = "{0}.{1}".format(method.__module__, method.__name__)
	frappe.local.request = frappe._dict(method="POST")
	frappe.is_whitelisted(method)
	if frappe.local.request.method not in frappe.allowed_http_methods_for_whitelisted_func[method]:
		frappe.throw_permission_error()
	return frappe.call(method, **dict(frappe.form_dict))


def _call_expecting_denial(method, **payload):
	writes_before = list(frappe._store.writes)
	try:
		result = dispatch(method, **payload)
	except frappe.PermissionError:
		result = None
		denied = True
	else:
		denied = False
	return denied, result, writes_before


class BranchPayrollAuthorizationTest(unittest.TestCase):
	def setUp(self):
		store = frappe._store
		store.docs = {}
		store.writes = []
		store.messages = []
		store.user_perms = {}
		store.defaults = {"Company": "Employer A"}
		store.system_settings = {"apply_strict_user_permissions": 0}
		frappe._provider_paths[:] = []
		PROVIDER_MODULE.calls = []
		frappe.session.user = SUPERVISOR
		frappe.flags = frappe._dict()
		for name in (
			"Employee",
			"Branch",
			"Payroll Voucher",
			"Time In",
			"Time Out",
			"Payroll Settings",
			"Annual Tax Table",
			"Salary Slip",
		):
			store.add_doctype(name, single=(name == "Payroll Settings"))
		store.link_fields = {
			"Employee": [self._field("reporting_branch", "Branch")],
			"Payroll Voucher": [
				self._field("employee", "Employee"),
				self._field("branch", "Branch"),
				self._field("book", "Payroll Book"),
			],
			"Branch": [],
			"Salary Slip": [self._field("employee", "Employee"), self._field("company", "Company")],
		}
		store.roles = {
			SUPERVISOR: ["Payroll Supervisor"],
			STAFF: ["Payroll Staff"],
			OPEN_USER: ["Payroll Supervisor"],
			NO_ROLE: [],
			"Guest": [],
		}
		for branch in (HOME, OTHER, SECRET):
			store.upsert_row("Branch", {"doctype": "Branch", "name": branch})
		self._employee(HOME_EMPLOYEE, "Home Employee", HOME, 100)
		self._employee(OTHER_EMPLOYEE, "Other Employee", OTHER, 250)
		self._employee(SECRET_EMPLOYEE, "Secret Employee", SECRET, 400)
		for employee, branch in (
			(HOME_EMPLOYEE, HOME),
			(OTHER_EMPLOYEE, OTHER),
			(SECRET_EMPLOYEE, SECRET),
		):
			_clock(employee, branch)
		store.upsert_row("Annual Tax Table", {
			"doctype": "Annual Tax Table",
			"name": TAX_TABLE,
			"active": 1,
			"items": [
				frappe._dict({"from": 0, "to": 10000000, "fixed": 50, "rate": 10}),
			],
		})
		store.upsert_row("Payroll Settings", {
			"doctype": "Payroll Settings",
			"name": "Payroll Settings",
			"income_tax_enabled": 1,
			"withholding_method": "Annual_Table_Per_Cycle",
			"default_annual_tax_table": TAX_TABLE,
			"deduct_contributions_from_tax_base": 0,
			"tax_base_income_items": [],
			"enable_night_differential": 0,
			"apply_rest_day_sunday": 0,
		})
		store.upsert_row("Payroll Voucher", {
			"doctype": "Payroll Voucher",
			"name": "EMP-OTHER-2026-06-15-Regular",
			"employee": OTHER_EMPLOYEE,
			"employee_name": "Other Employee",
			"branch": OTHER,
			"date_from": PERIOD,
			"date_to": PERIOD,
			"run_type": "Regular",
			"docstatus": 0,
			"net_pay": 1,
			"tax": 1,
		})
		self._restrict(SUPERVISOR, HOME)
		self._restrict(STAFF, HOME)

	def _field(self, fieldname, options):
		return types.SimpleNamespace(fieldname=fieldname, options=options, ignore_user_permissions=0)

	def _employee(self, name, employee_name, branch, hourly_rate):
		frappe._store.upsert_row("Employee", {
			"doctype": "Employee",
			"name": name,
			"employee_name": employee_name,
			"status": "Active",
			"company": "Employer A",
			"reporting_branch": branch,
			"basic_hours": 8,
			"hourly_rate": hourly_rate,
			"allow_incentive": 0,
			"hdmf_contribution": 0,
			"sss_contribution": 0,
			"phic_contribution": 0,
			"is_mwe": 0,
			"withholding_tax_exempt": 0,
		})

	def _restrict(self, user, branch):
		frappe._store.user_perms[user] = {"Branch": [{"doc": branch, "applicable_for": None}]}

	def _other_draft(self):
		return frappe._store.get("Payroll Voucher", "EMP-OTHER-2026-06-15-Regular")

	def _payload(self, branch):
		# ignore_permissions is stripped by frappe.call and must not widen access.
		return {
			"date_from": PERIOD,
			"date_to": PERIOD,
			"branch": branch,
			"ignore_permissions": True,
		}

	def test_guest_cannot_call_whitelisted_payroll(self):
		frappe.session.user = "Guest"
		with self.assertRaises(frappe.PermissionError):
			dispatch(preview_payroll, **self._payload(OTHER))

	def test_user_without_payroll_role_is_denied(self):
		frappe.session.user = NO_ROLE
		denied, result, _writes = _call_expecting_denial(preview_payroll, **self._payload(HOME))
		self.assertTrue(denied)
		self.assertIsNone(result)
		self.assertEqual(self._other_draft()["net_pay"], 1)

	def test_allowed_branch_preview_returns_that_employees_net_pay_and_tax(self):
		rows = dispatch(preview_payroll, **self._payload(HOME))
		self.assertEqual([row["employee"] for row in rows], [HOME_EMPLOYEE])
		self.assertEqual(rows[0]["net_pay"], 670.0)
		self.assertEqual(rows[0]["tax"], 130.0)
		self.assertEqual(self._other_draft()["net_pay"], 1)
		self.assertEqual(self._other_draft()["tax"], 1)

	def test_allowed_branch_run_writes_only_that_branch(self):
		dispatch(run_payroll, dry_run=0, **self._payload(HOME))
		home = [
			row for row in frappe._store.all("Payroll Voucher")
			if row.get("employee") == HOME_EMPLOYEE
		]
		self.assertEqual(len(home), 1)
		self.assertEqual(home[0]["branch"], HOME)
		self.assertEqual(home[0]["net_pay"], 670.0)
		self.assertEqual(home[0]["tax"], 130.0)
		self.assertEqual(self._other_draft()["net_pay"], 1)
		self.assertEqual(self._other_draft()["tax"], 1)

	def test_other_branch_preview_does_not_return_net_pay_or_tax(self):
		denied, result, writes_before = _call_expecting_denial(preview_payroll, **self._payload(OTHER))
		self.assertTrue(denied, "preview returned other-branch pay: {0}".format(result))
		self.assertIsNone(result)
		self.assertEqual(frappe._store.writes, writes_before)
		self.assertEqual(self._other_draft()["net_pay"], 1)
		self.assertEqual(self._other_draft()["tax"], 1)

	def test_other_branch_run_does_not_create_or_update_vouchers(self):
		denied, result, writes_before = _call_expecting_denial(run_payroll, dry_run=0, **self._payload(OTHER))
		self.assertTrue(
			denied,
			"run returned {0}; other draft net_pay={1} tax={2}".format(
				result, self._other_draft()["net_pay"], self._other_draft()["tax"]
			),
		)
		self.assertEqual(frappe._store.writes, writes_before)
		self.assertEqual(self._other_draft()["net_pay"], 1)
		self.assertEqual(self._other_draft()["tax"], 1)
		self.assertEqual(
			[row.get("employee") for row in frappe._store.all("Payroll Voucher")],
			[OTHER_EMPLOYEE],
		)

	def test_dry_run_of_other_branch_is_denied_and_writes_nothing(self):
		denied, result, writes_before = _call_expecting_denial(run_payroll, dry_run="1", **self._payload(OTHER))
		self.assertTrue(denied, "dry run returned: {0}".format(result))
		self.assertEqual(frappe._store.writes, writes_before)
		self.assertEqual(self._other_draft()["net_pay"], 1)

	def test_staff_user_cannot_preview_another_branch(self):
		frappe.session.user = STAFF
		denied, result, writes_before = _call_expecting_denial(preview_payroll, **self._payload(OTHER))
		self.assertTrue(denied, "staff preview returned: {0}".format(result))
		self.assertEqual(frappe._store.writes, writes_before)

	def test_staff_user_can_preview_own_branch(self):
		frappe.session.user = STAFF
		rows = dispatch(preview_payroll, **self._payload(HOME))
		self.assertEqual([row["employee"] for row in rows], [HOME_EMPLOYEE])
		self.assertEqual(rows[0]["net_pay"], 670.0)
		self.assertEqual(rows[0]["tax"], 130.0)

	def test_user_without_branch_restriction_can_preview_a_named_branch(self):
		# thirteenth_month_run._restricted_branches returns None when the user
		# has no Branch user permission. That user is trusted for every branch.
		frappe.session.user = OPEN_USER
		rows = dispatch(preview_payroll, **self._payload(OTHER))
		self.assertEqual([row["employee"] for row in rows], [OTHER_EMPLOYEE])
		self.assertEqual(rows[0]["net_pay"], 1750.0)
		self.assertEqual(rows[0]["tax"], 250.0)

	def test_thirteenth_month_preview_rejects_other_branch(self):
		denied, result, writes_before = _call_expecting_denial(
			preview_13th_month, date_from="2026-01-01", date_to="2026-12-31", branch=OTHER
		)
		self.assertTrue(denied, "13th month preview returned: {0}".format(result))
		self.assertEqual(frappe._store.writes, writes_before)

	def test_registered_provider_preview_is_not_invoked_for_another_branch(self):
		frappe._provider_paths.append(PROVIDER)
		denied, preview_result, writes_before = _call_expecting_denial(preview_payroll, **self._payload(OTHER))
		self.assertTrue(denied, "provider preview returned: {0}".format(preview_result))
		self.assertEqual(PROVIDER_MODULE.calls, [])
		self.assertEqual(frappe._store.writes, writes_before)

	def test_registered_provider_run_is_not_invoked_for_another_branch(self):
		frappe._provider_paths.append(PROVIDER)
		run_denied, run_result, writes_before = _call_expecting_denial(
			run_payroll, dry_run=0, **self._payload(OTHER)
		)
		self.assertTrue(run_denied, "provider run returned: {0}".format(run_result))
		self.assertEqual(PROVIDER_MODULE.calls, [])
		self.assertEqual(frappe._store.writes, writes_before)
		self.assertEqual(self._other_draft()["net_pay"], 1)

	def test_hrms_salary_slip_prepare_rejects_another_branch(self):
		store = frappe._store
		store.add_doctype("PH Payroll Settings")
		store.upsert_row("PH Payroll Settings", {
			"doctype": "PH Payroll Settings",
			"name": "SETTINGS-A",
			"company": "Employer A",
			"computation_engine": "Frappe HR Salary Slip",
		})
		denied, result, writes_before = _call_expecting_denial(
			prepare_salary_slips, date_from=PERIOD, date_to=PERIOD, branch=OTHER, company="Employer A"
		)
		self.assertTrue(denied, "salary slip prepare returned: {0}".format(result))
		self.assertEqual(frappe._store.writes, writes_before)
		self.assertEqual(store.all("Salary Slip"), [])

	def test_hrms_salary_slip_prepare_allows_the_permitted_branch(self):
		store = frappe._store
		store.add_doctype("PH Payroll Settings")
		store.upsert_row("PH Payroll Settings", {
			"doctype": "PH Payroll Settings",
			"name": "SETTINGS-A",
			"company": "Employer A",
			"computation_engine": "Frappe HR Salary Slip",
		})
		result = dispatch(
			prepare_salary_slips, date_from=PERIOD, date_to=PERIOD, branch=HOME, company="Employer A"
		)
		slips = store.all("Salary Slip")
		self.assertEqual(sorted(row.get("employee") for row in slips), [HOME_EMPLOYEE])
		self.assertEqual(result["count"], 1)
		self.assertEqual(self._other_draft()["net_pay"], 1)


if __name__ == "__main__":
	unittest.main()
