# Copyright (c) 2026, Agilasoft Technologies Inc. and contributors
# Runs the Frappe v16.65.0 permission functions against this app's Employee
# customization. Frappe 16.65.0 requires Python >=3.14, so the permission
# module is loaded from the vendored source instead of an installed package.

from __future__ import annotations

import ast
import importlib.util
import inspect
import json
import operator
import sys
import types
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[3]
CUSTOM_FILE = APP_ROOT / "phpayroll" / "ph_payroll" / "custom" / "employee.json"
INSTALL_FILE = APP_ROOT / "phpayroll" / "install.py"
PERMISSIONS_SOURCE = Path(__file__).resolve().parent / "frappe_v16_65_0" / "permissions.py"

# erpnext v16.63.0 erpnext/setup/doctype/employee/employee.json
# Omitted permlevel and if_owner are DocPerm defaults of 0
# (frappe v16.65.0 frappe/core/doctype/docperm/docperm.json).
STANDARD_EMPLOYEE_PERMS = (
	{
		"role": "Employee",
		"permlevel": 0,
		"if_owner": 0,
		"read": 1,
		"write": 0,
		"create": 0,
		"delete": 0,
		"submit": 0,
		"cancel": 0,
		"amend": 0,
		"report": 1,
		"export": 0,
		"import": 0,
		"share": 0,
		"print": 1,
		"email": 1,
		"select": 0,
	},
	{
		"role": "HR User",
		"permlevel": 0,
		"if_owner": 0,
		"read": 1,
		"write": 1,
		"create": 1,
		"delete": 1,
		"submit": 0,
		"cancel": 0,
		"amend": 0,
		"report": 1,
		"export": 1,
		"import": 1,
		"share": 1,
		"print": 1,
		"email": 1,
		"select": 0,
	},
	{
		"role": "HR Manager",
		"permlevel": 0,
		"if_owner": 0,
		"read": 1,
		"write": 1,
		"create": 1,
		"delete": 1,
		"submit": 0,
		"cancel": 0,
		"amend": 0,
		"report": 1,
		"export": 1,
		"import": 1,
		"share": 1,
		"print": 1,
		"email": 1,
		"select": 0,
	},
)

SENSITIVE_FIELDS = (
	"hourly_rate",
	"tin",
	"sss_no",
	"phic_no",
	"hdmf_no",
	"sss_contribution",
	"phic_contribution",
	"hdmf_contribution",
)

# Placeholders only. These are not real identifiers.
SENSITIVE_VALUES = {
	"hourly_rate": 98765.43,
	"tin": "TIN-PLACEHOLDER",
	"sss_no": "SSS-PLACEHOLDER",
	"phic_no": "PHIC-PLACEHOLDER",
	"hdmf_no": "HDMF-PLACEHOLDER",
	"sss_contribution": 111.11,
	"phic_contribution": 222.22,
	"hdmf_contribution": 333.33,
}

PAYROLL_ROLES = (
	"HR Manager",
	"HR User",
	"Payroll Processor",
	"Payroll Supervisor",
	"Payroll Staff",
)

NO_VALUE_FIELDS = frozenset(
	{
		"Section Break",
		"Column Break",
		"Tab Break",
		"Attachment Gallery",
		"HTML",
		"Table",
		"Table MultiSelect",
		"Button",
		"Image",
		"Fold",
		"Heading",
		"Vue Component",
	}
)

DATA_FIELDTYPES = frozenset(
	{
		"Currency",
		"Int",
		"Long Int",
		"Float",
		"Percent",
		"Check",
		"Small Text",
		"Long Text",
		"Code",
		"Text Editor",
		"Markdown Editor",
		"HTML Editor",
		"Date",
		"Datetime",
		"Time",
		"Text",
		"Data",
		"Link",
		"Dynamic Link",
		"Password",
		"Select",
		"Rating",
		"Read Only",
		"Attach",
		"Attach Image",
		"Signature",
		"Color",
		"Barcode",
		"Geolocation",
		"Duration",
		"Icon",
		"Phone",
		"Autocomplete",
		"JSON",
	}
)

DEFAULT_FIELDS = (
	"doctype",
	"name",
	"owner",
	"creation",
	"modified",
	"modified_by",
	"docstatus",
	"idx",
)

# erpnext v16.63.0 company_restriction.py. Employee links are not in this tuple.
RESTRICTABLE_MASTER_DOCTYPES = ("Item", "Customer", "Supplier")

OPERATOR_MAP = {
	"=": operator.eq,
	"!=": operator.ne,
}


def cint(value, default=0):
	"""frappe v16.65.0 frappe/utils/data.py cint."""
	if value is None:
		return default
	try:
		return int(value)
	except Exception:
		try:
			return int(float(value))
		except Exception:
			return default


def compare(val1, condition, val2, fieldtype=None):
	"""frappe v16.65.0 frappe/utils/data.py compare, without fieldtype casts."""
	if condition in OPERATOR_MAP:
		return OPERATOR_MAP[condition](val1, val2)
	return False


def _filter(data, filters, limit=None):
	"""frappe v16.65.0 frappe/model/document.py _filter."""
	out, prepared = [], {}
	if not data:
		return out
	if filters:
		for fieldname in filters:
			fval = filters[fieldname]
			if not isinstance(fval, tuple | list):
				fval = ("=", fval)
			prepared[fieldname] = fval
	for row in data:
		for fieldname, fval in prepared.items():
			if not compare(getattr(row, fieldname, None), fval[0], fval[1]):
				break
		else:
			out.append(row)
			if limit and len(out) >= limit:
				break
	return out


def mask_field_value(field, val):
	"""frappe v16.65.0 frappe/model/utils/mask.py mask_field_value."""
	if not val:
		return val
	if field.fieldtype == "Data" and field.options == "Phone":
		if len(val) > 3:
			return val[:3] + "XXXXXX"
		return "X" * len(val)
	if field.fieldtype == "Data" and field.options == "Email":
		email = val.split("@")
		return "XXXXXX@" + email[1] if len(email) > 1 else "XXXXXX"
	if field.fieldtype == "Date":
		return "XX-XX-XXXX"
	if field.fieldtype == "Time":
		return "XX:XX"
	if field.fieldtype == "Datetime":
		return "XX-XX-XXXX XX:XX"
	return "XXXXXXXX"


class _dict(dict):
	def __getattr__(self, key):
		if key in self:
			return self[key]
		raise AttributeError(key)

	def __setattr__(self, key, value):
		self[key] = value


class _Cache:
	def __init__(self):
		self._store = {}

	def hget(self, key, field):
		return self._store.get(("h", key, field))

	def hset(self, key, field, value):
		self._store[("h", key, field)] = value

	def get_value(self, key):
		return self._store.get(("v", key))

	def set_value(self, key, value):
		self._store[("v", key)] = value


class _Session:
	def __init__(self):
		self.user = "Administrator"


class _Local:
	def __init__(self):
		self.role_permissions = {}


FRAPPE = types.ModuleType("frappe")
FRAPPE._dict = _dict
FRAPPE.session = _Session()
FRAPPE.local = _Local()
FRAPPE.flags = _dict()
FRAPPE.cache = _Cache()
FRAPPE.request_cache = lambda fn: fn
FRAPPE._ = lambda text, *args, **kwargs: text
FRAPPE.msgprint = lambda *args, **kwargs: None
FRAPPE.as_unicode = lambda value, encoding="utf-8": "" if value is None else str(value)
FRAPPE.PermissionError = type("PermissionError", (Exception,), {})
FRAPPE.SQLError = type("SQLError", (Exception,), {})


def _get_all(doctype, *args, **kwargs):
	if doctype in ("Permission Type", "User Permission"):
		return []
	raise AssertionError(f"unexpected get_all for {doctype}")


FRAPPE.get_all = _get_all
FRAPPE.db = types.SimpleNamespace(SQLError=FRAPPE.SQLError, exists=lambda *args, **kwargs: False)

SHARE = types.ModuleType("frappe.share")
SHARE.get_shared = lambda *args, **kwargs: []
FRAPPE.share = SHARE

UTILS = types.ModuleType("frappe.utils")
UTILS.cint = cint
UTILS.cstr = lambda value, encoding="utf-8": FRAPPE.as_unicode(value, encoding)
FRAPPE.utils = UTILS

QUERY_BUILDER = types.ModuleType("frappe.query_builder")
QUERY_BUILDER.DocType = lambda name: name
FRAPPE.query_builder = QUERY_BUILDER


def get_doctype_ptype_map():
	"""frappe v16.65.0 permission_type.py. No custom Permission Type rows."""
	ptypes = FRAPPE.get_all(
		"Permission Type", fields=["perm_type", "doc_type"], order_by="perm_type", limit=0
	)
	mapping = {}
	for row in ptypes:
		mapping.setdefault(row.doc_type, [])
		if row.perm_type not in mapping[row.doc_type]:
			mapping[row.doc_type].append(row.perm_type)
	return mapping


PERMISSION_TYPE = types.ModuleType("frappe.core.doctype.permission_type.permission_type")
PERMISSION_TYPE.get_doctype_ptype_map = get_doctype_ptype_map

for name, module in {
	"frappe": FRAPPE,
	"frappe.share": SHARE,
	"frappe.utils": UTILS,
	"frappe.query_builder": QUERY_BUILDER,
	"frappe.core": types.ModuleType("frappe.core"),
	"frappe.core.doctype": types.ModuleType("frappe.core.doctype"),
	"frappe.core.doctype.permission_type": types.ModuleType("frappe.core.doctype.permission_type"),
	"frappe.core.doctype.permission_type.permission_type": PERMISSION_TYPE,
	"frappe.core.doctype.user_permission": types.ModuleType("frappe.core.doctype.user_permission"),
}.items():
	sys.modules[name] = module


def get_user_permissions(user=None):
	"""frappe v16.65.0 frappe/core/doctype/user_permission/user_permission.py."""
	if not user:
		user = FRAPPE.session.user
	if not user or user in ("Administrator", "Guest"):
		return {}
	cached = FRAPPE.cache.hget("user_permissions", user)
	if cached is not None:
		return cached
	out = {}

	def add_doc_to_perm(perm, doc_name, is_default, hide_descendants):
		if not out.get(perm.allow):
			out[perm.allow] = []
		out[perm.allow].append(
			FRAPPE._dict(
				{
					"doc": doc_name,
					"applicable_for": perm.get("applicable_for"),
					"is_default": is_default,
					"hide_descendants": hide_descendants,
				}
			)
		)

	try:
		for perm in FRAPPE.get_all(
			"User Permission",
			fields=["allow", "for_value", "applicable_for", "is_default", "hide_descendants"],
			filters={"user": user},
		):
			add_doc_to_perm(perm, perm.for_value, perm.is_default, perm.hide_descendants)
			if not FRAPPE.db.exists("DocType", perm.allow, cache=True):
				continue
			meta = FRAPPE.get_meta(perm.allow)
			if meta.is_nested_set() and not perm.hide_descendants:
				for descendant in FRAPPE.db.get_descendants(perm.allow, perm.for_value):
					add_doc_to_perm(perm, descendant, False, False)
		out = FRAPPE._dict(out)
		FRAPPE.cache.hset("user_permissions", user, out)
	except FRAPPE.db.SQLError:
		pass
	return out


USER_PERMISSION = types.ModuleType("frappe.core.doctype.user_permission.user_permission")
USER_PERMISSION.get_user_permissions = get_user_permissions
sys.modules["frappe.core.doctype.user_permission.user_permission"] = USER_PERMISSION

SPEC = importlib.util.spec_from_file_location("frappe.permissions", PERMISSIONS_SOURCE)
PERMISSIONS = importlib.util.module_from_spec(SPEC)
sys.modules["frappe.permissions"] = PERMISSIONS
SPEC.loader.exec_module(PERMISSIONS)
FRAPPE.permissions = PERMISSIONS


def _get_cached_signature_params(fn):
	signature = inspect.signature(fn)
	variable_kwargs = any(
		parameter.kind == inspect.Parameter.VAR_KEYWORD for parameter in signature.parameters.values()
	)
	return dict(signature.parameters), variable_kwargs


def get_newargs(fn, kwargs):
	"""frappe v16.65.0 frappe/__init__.py get_newargs."""
	parameters, variable_kwargs_exist = _get_cached_signature_params(fn)
	newargs = kwargs.copy() if variable_kwargs_exist else {key: value for key, value in kwargs.items() if key in parameters}
	newargs.pop("ignore_permissions", None)
	newargs.pop("flags", None)
	return newargs


def frappe_call(fn, *args, **kwargs):
	"""frappe v16.65.0 frappe/__init__.py call."""
	if isinstance(fn, str):
		module_name, attr = fn.rsplit(".", 1)
		fn = getattr(sys.modules[module_name], attr)
	return fn(*args, **get_newargs(fn, kwargs))


FRAPPE.call = frappe_call


def only_has_select_perm(doctype, user=None, ignore_permissions=False):
	"""frappe v16.65.0 frappe/__init__.py only_has_select_perm."""
	if ignore_permissions:
		return False
	user = user or FRAPPE.session.user
	role_permissions = PERMISSIONS.get_role_permissions(doctype, user=user)
	return role_permissions.get("select") and not role_permissions.get("read")


FRAPPE.only_has_select_perm = only_has_select_perm


def is_table(doctype):
	"""frappe.db.get_values DocType istable=1. Employee's istable is the default 0."""
	if doctype == "Employee":
		return False
	raise AssertionError(doctype)


FRAPPE.is_table = is_table

ASSIGNED_ROLES = {}


def get_roles(user=None, with_standard=True):
	"""Assigned roles plus the automatic roles added by frappe.permissions.get_roles."""
	user = user or FRAPPE.session.user
	if user == "Guest" or not user:
		return [PERMISSIONS.GUEST_ROLE]
	roles = list(ASSIGNED_ROLES.get(user, []))
	roles += [PERMISSIONS.ALL_USER_ROLE, PERMISSIONS.GUEST_ROLE, PERMISSIONS.SYSTEM_USER_ROLE]
	if not with_standard:
		roles = [role for role in roles if role not in PERMISSIONS.AUTOMATIC_ROLES]
	return roles


FRAPPE.get_roles = get_roles


def migrate_syncs_employee_customization():
	"""True when after_migrate calls sync_customizations for this app."""
	tree = ast.parse(INSTALL_FILE.read_text())
	for node in tree.body:
		if not isinstance(node, ast.FunctionDef) or node.name != "after_migrate":
			continue
		for child in ast.walk(node):
			if not isinstance(child, ast.Call):
				continue
			func = child.func
			name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
			if name != "sync_customizations":
				continue
			if child.args and isinstance(child.args[0], ast.Constant) and child.args[0].value == "phpayroll":
				return True
	return False


def load_employee_customization():
	if not migrate_syncs_employee_customization():
		return None
	# frappe.modules.utils.sync_customizations reads each custom/*.json and
	# applies it only when sync_on_migrate is set.
	if not CUSTOM_FILE.exists():
		return None
	data = json.loads(CUSTOM_FILE.read_text())
	if not data.get("sync_on_migrate"):
		return None
	if data.get("doctype") != "Employee":
		return None
	return data


def _field(row):
	payload = dict(row)
	payload["permlevel"] = cint(payload.get("permlevel") or 0)
	payload["doctype"] = "Custom Field"
	return _dict(payload)


def _perm(row):
	payload = dict(row)
	payload["permlevel"] = cint(payload.get("permlevel") or 0)
	payload["if_owner"] = cint(payload.get("if_owner") or 0)
	for right in PERMISSIONS.std_rights:
		payload[right] = cint(payload.get(right) or 0)
	payload["doctype"] = "Custom DocPerm"
	return _dict(payload)


class Meta:
	def __init__(self, fields, permissions):
		self.name = "Employee"
		self.istable = 0
		self.issingle = 0
		self.is_tree = 0
		self.is_submittable = 0
		self.allow_import = 0
		self.fields = fields
		self.permissions = permissions
		self.default_fields = list(DEFAULT_FIELDS)

	def get(self, key, filters=None, limit=None, default=None):
		if filters:
			return _filter(self.__dict__.get(key, []), filters, limit=limit)
		value = self.__dict__.get(key, default)
		if limit and isinstance(value, list | tuple) and len(value) > limit:
			return value[:limit]
		return value

	def get_link_fields(self):
		return self.get("fields", {"fieldtype": "Link", "options": ["!=", "[Select]"]})

	def get_table_fields(self, include_computed=False):
		return []

	def get_fieldnames_with_value(self, with_field_meta=False, with_virtual_fields=False):
		def is_value_field(df):
			return (df.fieldtype not in NO_VALUE_FIELDS) and (
				with_virtual_fields or not getattr(df, "is_virtual", False)
			)

		if with_field_meta:
			return [df for df in self.fields if is_value_field(df)]
		return [df.fieldname for df in self.fields if is_value_field(df)]

	def get_permissions(self, parenttype=None):
		if self.istable and parenttype:
			return FRAPPE.get_meta(parenttype).permissions
		return self.get("permissions", [])

	def get_permlevel_access(self, permission_type="read", parenttype=None, *, user=None):
		has_access_to = []
		roles = set(FRAPPE.get_roles(user))
		for perm in self.get_permissions(parenttype):
			if perm.role in roles and perm.get(permission_type):
				if perm.permlevel not in has_access_to:
					has_access_to.append(perm.permlevel)
		return has_access_to

	def get_masked_fields(self, parenttype=None):
		if FRAPPE.session.user == "Administrator":
			return []
		cache_key = f"masked_fields::{self.name}::{parenttype or ''}::{FRAPPE.session.user}"
		masked_fields = FRAPPE.cache.get_value(cache_key)
		if masked_fields is None:
			masked_fields = []
			permlevel_access = set(self.get_permlevel_access("mask", parenttype))
			for df in self.fields:
				if df.get("mask") and df.permlevel not in permlevel_access:
					df_copy = _dict(df)
					df_copy.mask_readonly = 1
					masked_fields.append(df_copy)
			FRAPPE.cache.set_value(cache_key, masked_fields)
		return masked_fields

	def get_valid_columns(self):
		return self.default_fields + [
			df.fieldname
			for df in self.get("fields")
			if not getattr(df, "is_virtual", False) and df.fieldtype in DATA_FIELDTYPES
		]

	def get_permitted_fieldnames(
		self,
		parenttype=None,
		*,
		user=None,
		permission_type="read",
		with_virtual_fields=True,
	):
		permitted_fieldnames = []
		if self.istable and not parenttype:
			return permitted_fieldnames
		if not permission_type:
			permission_type = "select" if FRAPPE.only_has_select_perm(self.name, user=user) else "read"
		if permission_type == "select":
			return []
		if not self.get_permissions(parenttype=parenttype):
			return self.get_fieldnames_with_value()
		permlevel_access = set(
			self.get_permlevel_access(permission_type=permission_type, parenttype=parenttype, user=user)
		)
		if 0 not in permlevel_access and permission_type in ("read", "select"):
			check_doctype = parenttype if self.istable and parenttype else self.name
			if FRAPPE.share.get_shared(check_doctype, user, rights=["read"], limit=1):
				permlevel_access.add(0)
		permitted_fieldnames.extend(
			df.fieldname
			for df in self.get_fieldnames_with_value(
				with_field_meta=True, with_virtual_fields=with_virtual_fields
			)
			if df.permlevel in permlevel_access
		)
		return permitted_fieldnames


def get_permitted_fields(doctype, parenttype=None, user=None, permission_type=None, *, ignore_virtual=False):
	"""frappe v16.65.0 frappe/model/__init__.py get_permitted_fields."""
	meta = FRAPPE.get_meta(doctype)
	valid_columns = meta.get_valid_columns()
	if permission_type is None:
		permission_type = "select" if FRAPPE.only_has_select_perm(doctype, user=user) else "read"
	permitted_fields = meta.get_permitted_fieldnames(
		parenttype=parenttype,
		user=user,
		permission_type=permission_type,
		with_virtual_fields=not ignore_virtual,
	)
	if permission_type == "select":
		return list(meta.default_fields)
	valid_columns = set(valid_columns)
	optional_fields = ("_user_tags", "_assign", "_liked_by", "_seen")
	result = [
		*meta.default_fields,
		*(fieldname for fieldname in optional_fields if fieldname in valid_columns),
	]
	if not permitted_fields:
		return result
	result.extend(permitted_fields)
	return result


def build_meta():
	data = load_employee_customization()
	fields = []
	# A standard value field keeps the all-permlevel-0 short circuit reachable.
	fields.append(_field({"fieldname": "employee_name", "fieldtype": "Data", "permlevel": 0, "label": "Full Name"}))
	fields.append(_field({"fieldname": "company", "fieldtype": "Link", "options": "Company", "permlevel": 0, "label": "Company"}))
	if data:
		for row in data.get("custom_fields") or []:
			fields.append(_field(row))
		# set_custom_permissions replaces DocPerm when any Custom DocPerm exists.
		permissions = [_perm(row) for row in data.get("custom_perms") or []]
		if not permissions:
			permissions = [_perm(row) for row in STANDARD_EMPLOYEE_PERMS]
	else:
		permissions = []
	return Meta(fields, permissions)


FRAPPE.get_meta = lambda doctype: build_meta()


def get_master_links(meta):
	"""erpnext v16.63.0 company_restriction.get_master_links."""
	return [
		(field.fieldname, field.options)
		for field in meta.get_link_fields()
		if field.options in RESTRICTABLE_MASTER_DOCTYPES
	]


def get_inherited_master_links(doctype):
	"""erpnext v16.63.0 company_restriction.get_inherited_master_links."""
	meta = FRAPPE.get_meta(doctype)
	if doctype in RESTRICTABLE_MASTER_DOCTYPES or meta.istable or meta.issingle:
		return []
	return get_master_links(meta)


def has_inherited_permission(doc, ptype=None, user=None):
	"""erpnext v16.63.0 company_restriction.has_inherited_permission.

	Employee link fields are not restrictable masters, so the function returns
	before it queries Company Restriction rows.
	"""
	if not get_inherited_master_links(doc.doctype):
		return True
	raise AssertionError(f"{doc.doctype} has restrictable master links; the rest of this hook reads the database")


def get_inherited_permission_query_conditions(user, doctype=None):
	"""erpnext v16.63.0 company_restriction.get_inherited_permission_query_conditions."""
	if not doctype or not get_inherited_master_links(doctype):
		return None
	raise AssertionError(f"{doctype} has restrictable master links; the rest of this hook reads the database")


COMPANY_RESTRICTION = types.ModuleType(
	"erpnext.stock.doctype.company_restriction.company_restriction"
)
COMPANY_RESTRICTION.has_inherited_permission = has_inherited_permission
COMPANY_RESTRICTION.get_inherited_permission_query_conditions = get_inherited_permission_query_conditions
sys.modules["erpnext.stock.doctype.company_restriction.company_restriction"] = COMPANY_RESTRICTION


def get_hooks(hook=None, app_name=None):
	"""Merge erpnext's wildcard Employee hooks with assignments in phpayroll.hooks."""
	hooks = {
		"has_permission": {
			"*": ["erpnext.stock.doctype.company_restriction.company_restriction.has_inherited_permission"],
		},
		"permission_query_conditions": {
			"*": [
				"erpnext.stock.doctype.company_restriction.company_restriction.get_inherited_permission_query_conditions"
			],
		},
	}
	hooks_path = APP_ROOT / "phpayroll" / "hooks.py"
	tree = ast.parse(hooks_path.read_text())
	for node in tree.body:
		if not isinstance(node, ast.Assign):
			continue
		for target in node.targets:
			if not isinstance(target, ast.Name) or target.id not in hooks or not isinstance(node.value, ast.Dict):
				continue
			for key, value in ast.literal_eval(node.value).items():
				methods = value if isinstance(value, list) else [value]
				hooks[target.id].setdefault(key, [])
				hooks[target.id][key] = list(hooks[target.id][key]) + list(methods)
	if hook:
		return hooks.get(hook, {})
	return hooks


FRAPPE.get_hooks = get_hooks


class EmployeeDoc:
	def __init__(self, values):
		self.__dict__.update(values)
		self.doctype = "Employee"
		self.flags = _dict()
		self.meta = build_meta()

	def get(self, key, filters=None, limit=None, default=None):
		if filters:
			return _filter(self.__dict__.get(key, []), filters, limit=limit)
		return self.__dict__.get(key, default)

	def set(self, key, value):
		setattr(self, key, value)

	def get_permissions(self):
		return self.meta.permissions

	def get_all_children(self, include_computed=True):
		return []

	def get_permlevel_access(self, permission_type="write"):
		allowed = []
		roles = FRAPPE.get_roles()
		for perm in self.get_permissions():
			if perm.role in roles and perm.get(permission_type) and perm.permlevel not in allowed:
				allowed.append(perm.permlevel)
		return allowed

	def mask_fields(self):
		mask_fields = FRAPPE.get_meta(self.doctype).get_masked_fields()
		for field in mask_fields:
			self.set(field.fieldname, mask_field_value(field, self.get(field.fieldname)))

	def apply_fieldlevel_read_permissions(self):
		"""frappe v16.65.0 Document.apply_fieldlevel_read_permissions."""
		if FRAPPE.session.user == "Administrator":
			return
		all_fields = self.meta.fields.copy()
		for table_field in self.meta.get_table_fields(include_computed=True):
			all_fields += FRAPPE.get_meta(table_field.options).fields or []
		if all(df.permlevel == 0 for df in all_fields):
			self.mask_fields()
			return
		has_access_to = self.get_permlevel_access("read")
		for df in self.meta.fields:
			if df.permlevel and hasattr(self, df.fieldname) and df.permlevel not in has_access_to:
				try:
					delattr(self, df.fieldname)
				except AttributeError:
					continue
		self.mask_fields()

	def as_dict(self):
		hidden = {"flags", "meta"}
		return {key: value for key, value in self.__dict__.items() if key not in hidden}


def requires_owner_constraint(role_permissions):
	"""frappe v16.65.0 frappe/model/db_query.py requires_owner_constraint."""
	if not role_permissions.get("has_if_owner_enabled"):
		return
	if_owner_perms = role_permissions.get("if_owner")
	if not if_owner_perms:
		return
	for perm_type in ("select", "read"):
		if role_permissions.get(perm_type) and perm_type not in if_owner_perms:
			return
	return True


def use_user(user, roles):
	FRAPPE.session.user = user
	ASSIGNED_ROLES[user] = list(roles)
	FRAPPE.local.role_permissions = {}
	FRAPPE.cache._store = {}


def coworker_document():
	values = {
		"name": "EMP-COWORKER",
		"owner": "Administrator",
		"employee_name": "Coworker",
		"company": "Acme",
	}
	values.update(SENSITIVE_VALUES)
	return EmployeeDoc(values)


def read_document(user, roles):
	"""frappe.client.get -> check_permission + apply_fieldlevel_read_permissions."""
	use_user(user, roles)
	doc = coworker_document()
	if not PERMISSIONS.has_permission("Employee", ptype="read", doc=doc, user=user, print_logs=False):
		return {"permitted": False, "values": {}}
	doc.apply_fieldlevel_read_permissions()
	return {"permitted": True, "values": doc.as_dict()}


def read_list(user, roles):
	"""frappe.client.get_list field filtering and owner/user-permission match."""
	use_user(user, roles)
	meta = build_meta()
	if not PERMISSIONS.has_permission("Employee", ptype="read", user=user, print_logs=False):
		if not only_has_select_perm("Employee", user=user):
			return {"permitted": False, "values": {}}
	role_permissions = PERMISSIONS.get_role_permissions(meta, user=user)
	doc = coworker_document()
	if requires_owner_constraint(role_permissions):
		visible = doc.owner == user
	elif role_permissions.get("read") or role_permissions.get("select"):
		# No User Permission rows: add_user_permissions appends nothing.
		visible = PERMISSIONS.has_user_permission(doc, user, ptype="read")
	else:
		visible = False
	for key in ("Employee", "*"):
		for method in FRAPPE.get_hooks("permission_query_conditions").get(key, []):
			# Invoke the hook. A SQL expression is not treated as a deny: it can
			# still match EMP-COWORKER. None means no extra row filter.
			FRAPPE.call(method, user, doctype="Employee")
	if not visible:
		return {"permitted": True, "values": {}}
	permitted = set(get_permitted_fields("Employee", user=user, permission_type="read"))
	row = {}
	for fieldname in ("name", *SENSITIVE_FIELDS):
		if fieldname in permitted:
			row[fieldname] = doc.get(fieldname)
	return {"permitted": True, "values": row}


def exposed_secrets(payload):
	encoded = json.dumps(payload, default=str)
	return [secret for secret in SENSITIVE_VALUES.values() if str(secret) in encoded]
