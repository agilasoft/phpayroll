# Copyright (c) 2026, Agilasoft Technologies Inc. and Contributors
# See license.txt
"""Employee access to Official Business.

These tests fail while an Employee-role user with no Employee user permission can
read or change another employee's official-business record. They pass once that
user can only read and save records for their own employee, and cannot export
or share the documents.

Run:
    python -m unittest phpayroll.ph_payroll.doctype.official_business.test_official_business_access
"""

from __future__ import annotations

import ast
import copy
import importlib
import importlib.util
import inspect
import os
import sqlite3
import subprocess
import sys
import types
import unittest
from pathlib import Path

FRAPPE_VERSION = "16.65.0"
REPO_ROOT = Path(__file__).resolve().parents[4]
FRAPPE_ROOT = Path(os.environ.get("FRAPPE_PATH", "/tmp/frappe"))

ATTACKER = "employee.user@example.com"
COWORKER_USER = "coworker.user@example.com"
HR_USER = "hr.user@example.com"
EMP_SELF = "EMP-SELF"
EMP_COWORKER = "EMP-COWORKER"

SENSITIVE_FIELDS = (
	"accomplishment_report",
	"customer",
	"location",
	"pending_tasks",
	"total_additional_costs",
)


def _load_module(name: str, path: Path):
	spec = importlib.util.spec_from_file_location(name, path)
	module = importlib.util.module_from_spec(spec)
	sys.modules[name] = module
	spec.loader.exec_module(module)
	return module


def _extract(path: Path, names: set[str], namespace: dict):
	tree = ast.parse(path.read_text())
	body = []
	for node in tree.body:
		if isinstance(node, ast.FunctionDef) and node.name in names:
			body.append(node)
		elif isinstance(node, ast.ClassDef):
			if node.name in names:
				body.append(node)
			else:
				for item in node.body:
					if isinstance(item, ast.FunctionDef) and item.name in names:
						body.append(item)
		elif isinstance(node, ast.Assign):
			targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
			if any(name in names for name in targets):
				body.append(node)
		elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
			if node.target.id in names:
				body.append(node)
	module = ast.Module(body=[ast.parse("from __future__ import annotations").body[0], *body], type_ignores=[])
	ast.fix_missing_locations(module)
	exec(compile(module, str(path), "exec"), namespace)


def _ensure_frappe_source():
	marker = FRAPPE_ROOT / "frappe" / "permissions.py"
	if marker.exists():
		return
	FRAPPE_ROOT.parent.mkdir(parents=True, exist_ok=True)
	subprocess.check_call(
		[
			"git",
			"clone",
			"--depth",
			"1",
			"--branch",
			f"v{FRAPPE_VERSION}",
			"https://github.com/frappe/frappe.git",
			str(FRAPPE_ROOT),
		]
	)


def _frappe_file(*parts: str) -> Path:
	_ensure_frappe_source()
	path = FRAPPE_ROOT.joinpath(*parts)
	if not path.exists():
		raise FileNotFoundError(path)
	return path


class _Store:
	def __init__(self):
		self.employees = {
			EMP_SELF: {
				"doctype": "Employee",
				"name": EMP_SELF,
				"user_id": ATTACKER,
				"employee_name": "Alex Employee",
			},
			EMP_COWORKER: {
				"doctype": "Employee",
				"name": EMP_COWORKER,
				"user_id": COWORKER_USER,
				"employee_name": "Blair Coworker",
			},
		}
		self.users = {
			ATTACKER: {"name": ATTACKER, "user_type": "System User"},
			COWORKER_USER: {"name": COWORKER_USER, "user_type": "System User"},
			HR_USER: {"name": HR_USER, "user_type": "System User"},
		}
		self.documents = {}
		self.shares = []
		self.writes = []
		self.db = sqlite3.connect(":memory:")
		self.db.row_factory = sqlite3.Row
		self.db.execute(
			"""
			CREATE TABLE "tabOfficial Business" (
				name TEXT PRIMARY KEY,
				employee TEXT,
				owner TEXT,
				docstatus INTEGER,
				accomplishment_report TEXT,
				customer TEXT,
				location TEXT,
				pending_tasks TEXT,
				total_additional_costs REAL
			)
			"""
		)

	def reset_documents(self):
		self.documents = {
			"OB-OWN": _ob(
				"OB-OWN",
				EMP_SELF,
				HR_USER,
				0,
				"own-draft-note",
				"Own Customer",
				"Own City",
				"Own pending task",
				10,
			),
			"OB-COWORKER-DRAFT": _ob(
				"OB-COWORKER-DRAFT",
				EMP_COWORKER,
				COWORKER_USER,
				0,
				"coworker-draft-note",
				"Coworker Customer",
				"Coworker City",
				"Coworker pending task",
				77,
			),
			"OB-COWORKER-SUBMITTED": _ob(
				"OB-COWORKER-SUBMITTED",
				EMP_COWORKER,
				HR_USER,
				1,
				"coworker-submitted-note",
				"Submitted Customer",
				"Submitted City",
				"Submitted pending task",
				88,
			),
			"OB-ATTACKER-OWNS": _ob(
				"OB-ATTACKER-OWNS",
				EMP_COWORKER,
				ATTACKER,
				0,
				"attacker-owned-coworker-note",
				"Taken Customer",
				"Taken City",
				"Taken pending task",
				99,
			),
		}
		self.shares = []
		self.writes = []
		self._sync_sql()

	def _sync_sql(self):
		self.db.execute('DELETE FROM "tabOfficial Business"')
		for doc in self.documents.values():
			self.db.execute(
				"""
				INSERT INTO "tabOfficial Business"
				(name, employee, owner, docstatus, accomplishment_report, customer, location,
				 pending_tasks, total_additional_costs)
				VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
				""",
				(
					doc["name"],
					doc["employee"],
					doc["owner"],
					doc["docstatus"],
					doc["accomplishment_report"],
					doc["customer"],
					doc["location"],
					doc["pending_tasks"],
					doc["total_additional_costs"],
				),
			)

	def snapshot(self):
		return copy.deepcopy({"documents": self.documents, "shares": self.shares, "writes": self.writes})


def _ob(name, employee, owner, docstatus, note, customer, location, pending, amount):
	return {
		"doctype": "Official Business",
		"name": name,
		"employee": employee,
		"employee_name": "Alex Employee" if employee == EMP_SELF else "Blair Coworker",
		"owner": owner,
		"docstatus": docstatus,
		"date": "2026-04-02",
		"number_of_days": 1,
		"purpose": "Client Visit",
		"location": location,
		"customer": customer,
		"accomplishment_report": note,
		"pending_tasks": pending,
		"total_additional_costs": amount,
		"additional_costs": [
			{
				"doctype": "Official Business Additional Cost",
				"name": f"{name}-COST",
				"parent": name,
				"parenttype": "Official Business",
				"parentfield": "additional_costs",
				"idx": 1,
				"description": "Transport",
				"date": "2026-04-02",
				"amount": amount,
				"remarks": f"cost-note-{amount}",
			}
		],
	}


STORE = _Store()
frappe = None
permissions = None
OfficialBusiness = None


def _match(doctype, filters):
	if doctype == "Employee":
		rows = list(STORE.employees.values())
	elif doctype == "User":
		rows = list(STORE.users.values())
	elif doctype == "Official Business":
		rows = list(STORE.documents.values())
	elif doctype == "DocShare":
		rows = list(STORE.shares)
	elif doctype == "Permission Type":
		return [
			frappe._dict(
				{
					"perm_type": "impersonate",
					"doc_type": "User",
				}
			)
		]
	elif doctype in ("User Permission", "Server Script", "Custom DocPerm"):
		return []
	else:
		return []

	if filters is None:
		return [frappe._dict(row) for row in rows]
	if isinstance(filters, str):
		filters = {"name": filters}
	matched = []
	for row in rows:
		if all(row.get(key) == value for key, value in filters.items()):
			matched.append(frappe._dict(row))
	return matched


def _install_frappe():
	global frappe, permissions, OfficialBusiness
	if frappe is not None:
		return

	_dict = _load_module(
		"frappe_dict_for_tests",
		_frappe_file("frappe/types/frappedict.py"),
	)._dict

	frappe_mod = types.ModuleType("frappe")
	frappe_mod.__path__ = []
	frappe_mod.__version__ = FRAPPE_VERSION
	frappe_mod._dict = _dict
	sys.modules["frappe"] = frappe_mod

	def _(message, *args, **kwargs):
		return message

	def bold(value):
		return str(value)

	class ValidationError(Exception):
		pass

	class PermissionError(ValidationError):
		pass

	class DoesNotExistError(Exception):
		pass

	class LinkValidationError(ValidationError):
		pass

	class AppNotInstalledError(Exception):
		pass

	frappe_mod.ValidationError = ValidationError
	frappe_mod.PermissionError = PermissionError
	frappe_mod.DoesNotExistError = DoesNotExistError
	frappe_mod.LinkValidationError = LinkValidationError
	frappe_mod.AppNotInstalledError = AppNotInstalledError
	frappe_mod._ = _
	frappe_mod.bold = bold
	frappe_mod.session = _dict(user=ATTACKER)
	frappe_mod.flags = _dict(in_install_db=False)
	frappe_mod.local = _dict(role_permissions={}, message_log=[], flags=_dict(), conf=_dict(developer_mode=0))
	frappe_mod.whitelist = lambda *a, **k: (lambda fn: fn)

	def throw(msg, exc=ValidationError, **kwargs):
		if inspect.isclass(exc):
			raise exc(str(msg))
		raise exc

	def msgprint(*args, **kwargs):
		exc = kwargs.get("raise_exception")
		if exc:
			throw(args[0] if args else "", exc)

	frappe_mod.throw = throw
	frappe_mod.msgprint = msgprint

	class _Cache:
		def __init__(self):
			self.values = {}
			self.hashes = {}

		def get_value(self, key, generator=None):
			if key not in self.values:
				if generator is None:
					return None
				self.values[key] = generator() if callable(generator) else generator
			return self.values[key]

		def set_value(self, key, value):
			self.values[key] = value

		def hget(self, key, field, generator=None):
			bucket = self.hashes.setdefault(key, {})
			if field not in bucket:
				if generator is None:
					return None
				bucket[field] = generator()
			return bucket[field]

		def hset(self, key, field, value):
			self.hashes.setdefault(key, {})[field] = value

	frappe_mod.cache = _Cache()
	frappe_mod.client_cache = _Cache()

	def get_value(doctype, filters=None, fieldname="name", **kwargs):
		as_dict = kwargs.get("as_dict")
		rows = _match(doctype, filters)
		if not rows:
			return None
		row = rows[0]
		if as_dict:
			return row
		if isinstance(fieldname, (list, tuple)):
			return tuple(row.get(field) for field in fieldname)
		return row.get(fieldname)

	def get_all(doctype, filters=None, fields=None, pluck=None, **kwargs):
		rows = _match(doctype, filters)
		if pluck:
			return [row.get(pluck) for row in rows]
		return rows

	def get_values(doctype, *args, **kwargs):
		filters = kwargs.get("filters")
		if doctype == "DocType" and filters == {"istable": 1}:
			return ["Official Business Additional Cost"]
		return []

	def set_value(doctype, name, field, value=None, **kwargs):
		STORE.writes.append((doctype, name, field, value))
		if doctype == "Official Business" and name in STORE.documents:
			if isinstance(field, dict):
				STORE.documents[name].update(field)
			else:
				STORE.documents[name][field] = value
			STORE._sync_sql()

	def escape(value, percent=True):
		if value is None:
			return "NULL"
		return "'" + str(value).replace("'", "''") + "'"

	def get_global(key):
		if key == "installed_apps":
			return '["frappe", "erpnext", "phpayroll"]'
		return None

	def exists(doctype, name=None, cache=False):
		filters = name if isinstance(name, dict) else {"name": name} if name else None
		return bool(_match(doctype, filters))

	db = types.SimpleNamespace(
		get_value=get_value,
		get_all=get_all,
		get_values=get_values,
		set_value=set_value,
		escape=escape,
		get_global=get_global,
		exists=exists,
		sql=lambda *a, **k: [],
		_disable_transaction_control=0,
		table_exists=lambda *a, **k: True,
	)
	frappe_mod.db = db
	frappe_mod.get_all = get_all
	frappe_mod.get_cached_value = get_value
	frappe_mod.as_json = lambda value, **kwargs: str(value)

	cint_ns = {"frappe": frappe_mod}
	_extract(_frappe_file("frappe/utils/data.py"), {"cint", "cstr"}, cint_ns)
	cint_ns["cstr"] = lambda value, encoding="utf-8": "" if value is None else str(value)
	frappe_mod.utils = types.ModuleType("frappe.utils")
	frappe_mod.utils.cint = cint_ns["cint"]
	frappe_mod.utils.cstr = cint_ns["cstr"]
	sys.modules["frappe.utils"] = frappe_mod.utils

	import pypika
	from pypika import Table
	from pypika.terms import Term

	def DocType(name):
		return Table(name)

	class _QB:
		def __init__(self):
			self._table = None

		def from_(self, table):
			self._table = table
			return self

		def where(self, *args, **kwargs):
			return self

		def select(self, *args, **kwargs):
			return self

		def run(self, pluck=False):
			table_name = getattr(self._table, "_table_name", "")
			if table_name == "Has Role":
				return ["Employee"]
			return []

	frappe_mod.qb = types.SimpleNamespace(DocType=DocType, from_=_QB().from_)
	# from_ on a fresh builder each call
	def qb_from(table):
		return _QB().from_(table)

	frappe_mod.qb.from_ = qb_from
	query_builder = types.ModuleType("frappe.query_builder")
	query_builder.DocType = DocType
	sys.modules["frappe.query_builder"] = query_builder

	perm_type_mod = types.ModuleType("frappe.core.doctype.permission_type.permission_type")

	def site_cache(fn):
		return fn

	ptype_ns = {
		"frappe": frappe_mod,
		"defaultdict": __import__("collections").defaultdict,
		"site_cache": site_cache,
	}
	_extract(
		_frappe_file("frappe/core/doctype/permission_type/permission_type.py"),
		{"get_doctype_ptype_map"},
		ptype_ns,
	)
	perm_type_mod.get_doctype_ptype_map = ptype_ns["get_doctype_ptype_map"]
	sys.modules["frappe.core.doctype.permission_type.permission_type"] = perm_type_mod

	user_perm_ns = {"frappe": frappe_mod}
	_extract(
		_frappe_file("frappe/core/doctype/user_permission/user_permission.py"),
		{"get_user_permissions"},
		user_perm_ns,
	)
	user_perm_mod = types.ModuleType("frappe.core.doctype.user_permission.user_permission")
	user_perm_mod.get_user_permissions = user_perm_ns["get_user_permissions"]
	sys.modules["frappe.core.doctype.user_permission.user_permission"] = user_perm_mod

	script_ns = {"frappe": frappe_mod}
	_extract(
		_frappe_file("frappe/core/doctype/server_script/server_script_utils.py"),
		{"get_server_script_map"},
		script_ns,
	)
	script_mod = types.ModuleType("frappe.core.doctype.server_script.server_script_utils")
	script_mod.get_server_script_map = script_ns["get_server_script_map"]
	sys.modules["frappe.core.doctype.server_script.server_script_utils"] = script_mod

	perm_names = {
		"std_rights",
		"GUEST_ROLE",
		"ALL_USER_ROLE",
		"SYSTEM_USER_ROLE",
		"ADMIN_ROLE",
		"AUTOMATIC_ROLES",
		"print_has_permission_check_logs",
		"_debug_log",
		"_pop_debug_log",
		"has_permission",
		"get_doc_permissions",
		"get_user_permissions",
		"get_role_permissions",
		"has_user_permission",
		"has_controller_permissions",
		"get_roles",
		"is_system_user",
		"can_export",
		"get_rights",
		"allow_everything",
		"get_allowed_docs_for_doctype",
		"filter_allowed_docs_for_doctype",
		"push_perm_check_log",
		"get_doc_name",
		"check_doctype_permission",
	}
	perm_ns = {
		"frappe": frappe_mod,
		"copy": copy,
		"functools": __import__("functools"),
		"cint": cint_ns["cint"],
		"cstr": cint_ns["cstr"],
		"_": _,
		"msgprint": msgprint,
		"get_doctype_ptype_map": ptype_ns["get_doctype_ptype_map"],
		"DocType": DocType,
	}
	share_mod = types.ModuleType("frappe.share")
	sys.modules["frappe.share"] = share_mod
	frappe_mod.share = share_mod
	_extract(_frappe_file("frappe/share.py"), {"get_shared", "check_share_permission"}, {**perm_ns, "cint": cint_ns["cint"]})
	# check_share_permission extracted into a throwaway; redo into share_mod namespace
	share_ns = {**perm_ns, "cint": cint_ns["cint"]}
	_extract(_frappe_file("frappe/share.py"), {"get_shared", "check_share_permission"}, share_ns)
	share_mod.get_shared = share_ns["get_shared"]
	share_mod.check_share_permission = share_ns["check_share_permission"]

	_extract(_frappe_file("frappe/permissions.py"), perm_names, perm_ns)
	permissions_mod = types.ModuleType("frappe.permissions")
	for key, value in perm_ns.items():
		if key in perm_names:
			setattr(permissions_mod, key, value)
	sys.modules["frappe.permissions"] = permissions_mod
	frappe_mod.permissions = permissions_mod
	frappe_mod.local.session = frappe_mod.session

	def get_roles(username=None):
		if not frappe_mod.local.session or not frappe_mod.local.session.user:
			return ["Guest"]
		return permissions_mod.get_roles(username or frappe_mod.local.session.user)

	def get_system_settings(key):
		# System Settings checks default to 0. disable_document_sharing and
		# apply_strict_user_permissions are Check fields, stored as integers.
		return 0

	frappe_mod.get_roles = get_roles
	frappe_mod.get_system_settings = get_system_settings

	init_names = {
		"has_permission",
		"get_installed_apps",
		"get_module",
		"get_attr",
		"call",
		"_get_cached_signature_params",
		"get_newargs",
		"append_hook",
		"get_hooks",
		"get_doc_hooks",
		"is_table",
	}
	init_ns = {
		"frappe": frappe_mod,
		"importlib": importlib,
		"inspect": inspect,
		"functools": __import__("functools"),
		"orjson": __import__("orjson"),
		"flags": frappe_mod.flags,
		"local": frappe_mod.local,
		"db": db,
		"client_cache": frappe_mod.client_cache,
		"cache": frappe_mod.cache,
		"_dict": _dict,
		"_": _,
		"throw": throw,
		"PermissionError": PermissionError,
		"AppNotInstalledError": AppNotInstalledError,
		"request_cache": (lambda fn: fn),
		"site_cache": (lambda fn: fn),
	}
	_extract(_frappe_file("frappe/__init__.py"), init_names, init_ns)
	for key in init_names:
		setattr(frappe_mod, key, init_ns[key])

	def get_hooks(hook=None, default="_KEEP_DEFAULT_LIST", app_name=None):
		if not hasattr(get_hooks, "merged"):
			merged = {}
			for module_name, path in (
				("frappe.hooks", _frappe_file("frappe/hooks.py")),
				("phpayroll.hooks", REPO_ROOT / "phpayroll/hooks.py"),
			):
				spec = importlib.util.spec_from_file_location(module_name, path)
				module = importlib.util.module_from_spec(spec)
				sys.modules[module_name] = module
				spec.loader.exec_module(module)
				for key, value in inspect.getmembers(module):
					if key.startswith("_") or isinstance(value, (type, types.ModuleType, types.FunctionType)):
						continue
					init_ns["append_hook"](merged, key, value)
			get_hooks.merged = merged
		hooks = get_hooks.merged
		if hook:
			return hooks.get(hook, ([] if default == "_KEEP_DEFAULT_LIST" else default))
		return frappe_mod._dict(hooks)

	frappe_mod.get_hooks = get_hooks
	init_ns["get_hooks"] = get_hooks

	# is_table and get_hooks close over the frappe module globals in the real
	# package. The extracted copies use the namespace above, which already
	# points at the same objects.

	frappe = frappe_mod
	permissions = permissions_mod
	meta = _build_meta()
	child_meta = _build_child_meta()

	def get_meta(doctype):
		if doctype == "Official Business":
			return meta
		if doctype == "Official Business Additional Cost":
			return child_meta
		blank = types.SimpleNamespace(
			name=doctype,
			issingle=0,
			istable=0,
			is_virtual=0,
			is_submittable=0,
			allow_import=0,
			permissions=[],
			fields=[],
			get_link_fields=lambda: [],
			get_field=lambda fieldname: None,
			get=lambda key, default=None: [] if key == "permissions" else default,
		)
		return blank

	frappe_mod.get_meta = get_meta

	document_mod = types.ModuleType("frappe.model.document")

	class Document:
		def __init__(self, *args, **kwargs):
			self.flags = frappe_mod._dict()
			self.doctype = None
			self.name = None
			self._doc_before_save = None
			data = {}
			if args and isinstance(args[0], dict):
				data = args[0]
			elif kwargs:
				data = kwargs
			else:
				raise ValueError("Official Business test documents are built from a dict")
			self.init_from_dict(data)

		def init_from_dict(self, data):
			for key, value in data.items():
				if key in {"flags", "_doc_before_save", "_action"}:
					continue
				setattr(self, key, copy.deepcopy(value) if key == "additional_costs" else value)

		def get(self, key, default=None):
			return getattr(self, key, default)

		def set(self, key, value):
			setattr(self, key, value)

		@property
		def meta(self):
			return get_meta(self.doctype)

		def get_all_children(self, include_computed=False):
			children = []
			for row in self.get("additional_costs") or []:
				if isinstance(row, Document):
					children.append(row)
				else:
					children.append(Document(row))
			return children

		def as_dict(self):
			out = {}
			for key, value in self.__dict__.items():
				if key.startswith("_") or key in {"flags"}:
					continue
				out[key] = copy.deepcopy(value)
			return out

		def is_new(self):
			return bool(self.get("__islocal"))

		def load_doc_before_save(self, raise_exception=False):
			self._doc_before_save = None
			if self.is_new() or not self.get("name"):
				return
			if self.name not in STORE.documents:
				if raise_exception:
					raise DoesNotExistError(self.name)
				return
			self._doc_before_save = get_doc(self.doctype, self.name)

		def get_doc_before_save(self):
			return self._doc_before_save

		def check_permission(self, permtype="read", permlevel=None):
			if not self.has_permission(permtype):
				raise PermissionError(permtype)

		def has_permission(self, permtype="read", debug=False, user=None):
			if self.flags.ignore_permissions:
				return True
			return permissions_mod.has_permission(self.doctype, permtype, self, debug=debug, user=user)

		def _handle_permission_failure(self, perm_type):
			raise PermissionError(perm_type)

		def run_method(self, method, *args, **kwargs):
			method_object = getattr(self, method, None)
			if callable(method_object):
				return method_object(*args, **kwargs)
			hooks = frappe_mod.get_doc_hooks()
			handlers = hooks.get(self.doctype, {}).get(method, []) + hooks.get("*", {}).get(method, [])
			for handler in handlers:
				frappe_mod.call(handler, self)

		def run_before_save_methods(self):
			if self._action in ("save", "submit"):
				self.run_method("before_validate")
			if self.flags.ignore_validate:
				return
			if self._action == "save":
				self.run_method("validate")
				self.run_method("before_save")
			elif self._action == "submit":
				self.run_method("validate")
				self.run_method("before_submit")

	document_mod.Document = Document
	sys.modules["frappe.model.document"] = document_mod
	model_mod = types.ModuleType("frappe.model")
	model_mod.document = document_mod
	sys.modules["frappe.model"] = model_mod

	if str(REPO_ROOT) not in sys.path:
		sys.path.insert(0, str(REPO_ROOT))
	controller = importlib.import_module(
		"phpayroll.ph_payroll.doctype.official_business.official_business"
	)
	# A later fix imports this module. Reload so a changed controller is picked up
	# when the test process is fresh; within one process the class is the one imported.
	OfficialBusiness = controller.OfficialBusiness

	def controller_for(doctype):
		if doctype == "Official Business":
			return OfficialBusiness
		return Document

	def get_doc(*args, **kwargs):
		if args and isinstance(args[0], dict):
			data = args[0]
			return controller_for(data.get("doctype"))(copy.deepcopy(data))
		if len(args) >= 2 and isinstance(args[0], str):
			doctype, name = args[0], args[1]
			if doctype == "Official Business":
				if name not in STORE.documents:
					raise DoesNotExistError(name)
				return controller_for(doctype)(copy.deepcopy(STORE.documents[name]))
			raise DoesNotExistError(name)
		if kwargs:
			return controller_for(kwargs.get("doctype"))(copy.deepcopy(kwargs))
		raise ValueError(args)

	def get_lazy_doc(doctype, name, for_update=None, check_permission=None):
		doc = get_doc(doctype, name)
		if check_permission:
			doc.check_permission(check_permission if isinstance(check_permission, str) else "read")
		return doc

	frappe_mod.get_doc = get_doc
	frappe_mod.get_lazy_doc = get_lazy_doc
	frappe_mod.new_doc = lambda doctype: controller_for(doctype)({"doctype": doctype, "__islocal": 1})

	query_names = {
		"RawCriterion",
		"get_user_permission_conditions",
		"get_doctype_link_fields",
		"get_permission_conditions",
		"get_permission_query_conditions",
		"requires_owner_constraint",
		"get_queried_tables",
	}
	from pypika.terms import Criterion

	class RawCriterion(Term):
		def __init__(self, sql_string: str):
			self.sql_string = sql_string
			super().__init__()

		def get_sql(self, **kwargs):
			return self.sql_string

	query_ns = {
		"frappe": frappe_mod,
		"Criterion": Criterion,
		"RawCriterion": RawCriterion,
		"Term": Term,
		"Any": object,
		"Table": Table,
	}
	# Prefer the class shipped in this Frappe version.
	real_query_ns = {
		"frappe": frappe_mod,
		"Criterion": Criterion,
		"Term": Term,
		"Any": object,
		"get_server_script_map": script_ns["get_server_script_map"],
	}
	_extract(_frappe_file("frappe/database/query.py"), {"RawCriterion"}, real_query_ns)
	query_ns["RawCriterion"] = real_query_ns["RawCriterion"]
	_extract(_frappe_file("frappe/database/query.py"), query_names - {"RawCriterion"}, query_ns)

	class ListEngine:
		pass

	for name in (
		"get_user_permission_conditions",
		"get_doctype_link_fields",
		"get_permission_conditions",
		"get_permission_query_conditions",
		"requires_owner_constraint",
		"get_queried_tables",
	):
		setattr(ListEngine, name, query_ns[name])

	frappe_mod._list_engine_class = ListEngine


def _field(field):
	data = dict(field)
	data.setdefault("ignore_user_permissions", 0)
	return frappe._dict(data)


def _perm(perm):
	row = {ptype: 0 for ptype in permissions.std_rights}
	row.update(perm)
	row.setdefault("permlevel", 0)
	row.setdefault("if_owner", 0)
	return frappe._dict(row)


def _build_meta():
	import json

	raw = json.loads(
		(REPO_ROOT / "phpayroll/ph_payroll/doctype/official_business/official_business.json").read_text()
	)
	fields = [_field(field) for field in raw["fields"]]
	meta = types.SimpleNamespace(
		name="Official Business",
		issingle=0,
		istable=0,
		is_virtual=0,
		is_submittable=1,
		allow_import=0,
		track_seen=0,
		permissions=[_perm(perm) for perm in raw["permissions"]],
		fields=fields,
	)
	meta.get_link_fields = lambda: [field for field in fields if field.fieldtype == "Link"]
	meta.get_field = lambda fieldname: next((field for field in fields if field.fieldname == fieldname), None)
	meta.get = lambda key, default=None: meta.permissions if key == "permissions" else getattr(meta, key, default)
	return meta


def _build_child_meta():
	import json

	raw = json.loads(
		(
			REPO_ROOT / "phpayroll/ph_payroll/doctype/official_business_additional_cost/official_business_additional_cost.json"
		).read_text()
	)
	fields = [_field(field) for field in raw["fields"]]
	meta = types.SimpleNamespace(
		name="Official Business Additional Cost",
		issingle=0,
		istable=1,
		is_virtual=0,
		is_submittable=0,
		allow_import=0,
		permissions=[],
		fields=fields,
	)
	meta.get_link_fields = lambda: []
	meta.get = lambda key, default=None: [] if key == "permissions" else getattr(meta, key, default)
	return meta


def _act_as(user):
	_install_frappe()
	frappe.session.user = user
	frappe.local.role_permissions = {}
	frappe.cache.hashes.pop("roles", None)
	frappe.cache.hashes.pop("user_permissions", None)


def _read(name, user=ATTACKER):
	"""Desk open: frappe.desk.form.load.getdoc loads the row, then check_permission('read')."""
	_act_as(user)
	doc = frappe.get_doc("Official Business", name)
	doc.check_permission("read")
	return doc.as_dict()


def _list(user=ATTACKER):
	"""Desk list: reportview.get -> Engine.get_permission_conditions. No condition means every row."""
	_act_as(user)
	engine = frappe._list_engine_class()
	engine.doctype = "Official Business"
	engine.permission_doctype = "Official Business"
	engine.permission_table = frappe.qb.DocType("tabOfficial Business")
	engine.table = engine.permission_table
	engine.user = user
	engine.ignore_user_permissions = False
	engine.reference_doctype = None
	engine.apply_permissions = True
	engine.query = types.SimpleNamespace(_from=[], _joins=[])
	condition = engine.get_permission_conditions("Official Business", engine.permission_table)
	sql = 'SELECT name FROM "tabOfficial Business"'
	params = []
	if condition is not None:
		rendered = condition.get_sql(quote_char='"')
		sql += f" WHERE {rendered}"
	return [row["name"] for row in STORE.db.execute(sql, params)]


def _persist_from(doc):
	data = doc.as_dict()
	data["additional_costs"] = copy.deepcopy(doc.get("additional_costs") or [])
	STORE.documents[doc.name] = data
	STORE.writes.append(("Official Business", doc.name, "save", data["accomplishment_report"]))
	STORE._sync_sql()


def _save(payload, user=ATTACKER):
	"""Desk save: savedocs builds a document from the request, then Document._save.

	check_permission runs before validate, and validate runs before db_update.
	"""
	_act_as(user)
	before = STORE.snapshot()
	doc = frappe.get_doc(copy.deepcopy(payload))
	doc._action = "save"
	try:
		if doc.get("__islocal") or not doc.get("name"):
			doc.owner = frappe.session.user
			doc.check_permission("create")
			doc.load_doc_before_save()
			doc.run_before_save_methods()
			if not doc.get("name"):
				doc.name = f"OB-NEW-{len(STORE.documents) + 1}"
			_persist_from(doc)
		else:
			doc.check_permission("write")
			doc.load_doc_before_save(raise_exception=True)
			doc.run_before_save_methods()
			_persist_from(doc)
	except Exception:
		if STORE.snapshot() != before:
			raise AssertionError("Official Business changed before the save was refused") from None
		raise
	return doc


def _share(name, target_user, user=ATTACKER):
	"""frappe.share.add_docshare calls check_share_permission before writing DocShare."""
	_act_as(user)
	before = STORE.snapshot()
	doc = frappe.get_doc("Official Business", name)
	try:
		if not frappe.permissions.has_permission(doc.doctype, "share", doc, user=user):
			frappe.throw("No permission to share Official Business " + name, frappe.PermissionError)
		STORE.shares.append(
			{
				"user": target_user,
				"share_doctype": "Official Business",
				"share_name": name,
				"read": 1,
				"everyone": 0,
			}
		)
	except Exception:
		if STORE.snapshot() != before:
			raise AssertionError("A share was written before the share was refused") from None
		raise


class TestOfficialBusinessEmployeeAccess(unittest.TestCase):
	def setUp(self):
		_install_frappe()
		STORE.reset_documents()
		_act_as(ATTACKER)
		self.assertEqual(
			frappe.permissions.get_user_permissions(ATTACKER),
			{},
			"the employee under test must not already be limited by a User Permission",
		)

	def test_employee_cannot_read_coworker_draft(self):
		with self.assertRaises((frappe.PermissionError, frappe.ValidationError)):
			visible = _read("OB-COWORKER-DRAFT")
			self.fail(f"draft was readable: {visible['customer']} {visible['additional_costs']}")

	def test_employee_cannot_read_coworker_submitted_record(self):
		with self.assertRaises((frappe.PermissionError, frappe.ValidationError)):
			visible = _read("OB-COWORKER-SUBMITTED")
			self.fail(f"submitted record was readable: {visible['accomplishment_report']}")

	def test_employee_cannot_read_coworker_record_they_created(self):
		with self.assertRaises((frappe.PermissionError, frappe.ValidationError)):
			visible = _read("OB-ATTACKER-OWNS")
			self.fail(f"owned coworker record was readable: {visible['customer']}")

	def test_employee_can_read_own_record_created_by_hr(self):
		visible = _read("OB-OWN")
		self.assertEqual(visible["employee"], EMP_SELF)
		self.assertEqual(visible["accomplishment_report"], "own-draft-note")
		self.assertEqual(visible["customer"], "Own Customer")
		self.assertEqual(visible["additional_costs"][0]["amount"], 10)

	def test_list_returns_only_that_employees_records(self):
		names = _list()
		self.assertIn("OB-OWN", names)
		self.assertNotIn("OB-COWORKER-DRAFT", names)
		self.assertNotIn("OB-COWORKER-SUBMITTED", names)
		self.assertNotIn("OB-ATTACKER-OWNS", names)

	def test_employee_cannot_save_coworker_draft(self):
		payload = copy.deepcopy(STORE.documents["OB-COWORKER-DRAFT"])
		payload["accomplishment_report"] = "tampered-note"
		payload["customer"] = "Tampered Customer"
		payload["additional_costs"][0]["amount"] = 1
		payload["total_additional_costs"] = 1
		with self.assertRaises((frappe.PermissionError, frappe.ValidationError)):
			_save(payload)
		stored = STORE.documents["OB-COWORKER-DRAFT"]
		self.assertEqual(stored["accomplishment_report"], "coworker-draft-note")
		self.assertEqual(stored["customer"], "Coworker Customer")
		self.assertEqual(stored["additional_costs"][0]["amount"], 77)

	def test_save_checks_the_stored_document_not_a_rewritten_employee(self):
		payload = copy.deepcopy(STORE.documents["OB-COWORKER-DRAFT"])
		payload["employee"] = EMP_SELF
		payload["accomplishment_report"] = "tampered-note"
		with self.assertRaises((frappe.PermissionError, frappe.ValidationError)):
			_save(payload)
		stored = STORE.documents["OB-COWORKER-DRAFT"]
		self.assertEqual(stored["employee"], EMP_COWORKER)
		self.assertEqual(stored["accomplishment_report"], "coworker-draft-note")

	def test_employee_can_save_own_draft(self):
		payload = copy.deepcopy(STORE.documents["OB-OWN"])
		payload["accomplishment_report"] = "updated-own-note"
		payload["pending_tasks"] = "Updated own task"
		_save(payload)
		stored = STORE.documents["OB-OWN"]
		self.assertEqual(stored["accomplishment_report"], "updated-own-note")
		self.assertEqual(stored["pending_tasks"], "Updated own task")
		self.assertEqual(stored["employee"], EMP_SELF)

	def test_employee_cannot_create_for_a_coworker(self):
		payload = _ob(
			None,
			EMP_COWORKER,
			ATTACKER,
			0,
			"new-coworker-note",
			"New Customer",
			"New City",
			"New task",
			15,
		)
		payload["name"] = None
		payload["__islocal"] = 1
		with self.assertRaises((frappe.PermissionError, frappe.ValidationError)):
			_save(payload)
		self.assertNotIn("new-coworker-note", [doc["accomplishment_report"] for doc in STORE.documents.values()])

	def test_employee_can_create_for_self(self):
		payload = _ob(
			None,
			EMP_SELF,
			ATTACKER,
			0,
			"new-own-note",
			"New Own Customer",
			"New Own City",
			"New own task",
			12,
		)
		payload["name"] = None
		payload["__islocal"] = 1
		_save(payload)
		notes = [doc["accomplishment_report"] for doc in STORE.documents.values()]
		self.assertIn("new-own-note", notes)

	def test_employee_cannot_export(self):
		_act_as(ATTACKER)
		self.assertFalse(frappe.permissions.can_export("Official Business"))
		self.assertFalse(frappe.permissions.can_export("Official Business", is_owner=True))

	def test_employee_cannot_share_and_no_share_is_written(self):
		with self.assertRaises((frappe.PermissionError, frappe.ValidationError)):
			_share("OB-COWORKER-DRAFT", COWORKER_USER)
		with self.assertRaises((frappe.PermissionError, frappe.ValidationError)):
			_share("OB-OWN", COWORKER_USER)
		self.assertEqual(STORE.shares, [])

	def test_print_and_email_do_not_reveal_coworker_record(self):
		_act_as(ATTACKER)
		with self.assertRaises(frappe.PermissionError):
			frappe.has_permission("Official Business", "print", "OB-COWORKER-DRAFT", throw=True)
		with self.assertRaises(frappe.PermissionError):
			frappe.has_permission("Official Business", "email", "OB-COWORKER-SUBMITTED", throw=True)
		self.assertTrue(frappe.has_permission("Official Business", "print", "OB-OWN", user=ATTACKER))
		self.assertTrue(frappe.has_permission("Official Business", "email", "OB-OWN", user=ATTACKER))


if __name__ == "__main__":
	unittest.main()
