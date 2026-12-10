# Copyright (c) 2026, Agilasoft Technologies Inc. and contributors
# For license information, please see license.txt
"""Employee Self Service must not read or change another employee's cash advance.

These tests exercise the document permission path (Frappe 16.65.0
``frappe.permissions.has_permission`` / role permissions / user permissions /
``permission_query_conditions``) and the payroll readers
``fetch_cash_advance`` and ``cash_advance_for_date``. They fail while a
self-service user can open or edit a coworker's advance and that edit changes
the amount payroll deducts.

Run (framework source is the frappe 16.65.0 tree, or an installed ``frappe``):

    git clone --depth 1 --branch v16.65.0 https://github.com/frappe/frappe.git /tmp/frappe-v16.65.0
    FRAPPE_SOURCE=/tmp/frappe-v16.65.0 python -m unittest \\
        phpayroll.ph_payroll.doctype.cash_advance.test_cash_advance_access
"""

from __future__ import annotations

import importlib
import importlib.util
import inspect
import os
import sys
import types
import unittest


ESS_USER = "ess-user@example.com"
OTHER_USER = "other-user@example.com"
PAYROLL_USER = "payroll-staff@example.com"
EMP_SELF = "EMP-SELF"
EMP_OTHER = "EMP-OTHER"
PAY_DATE = "2026-03-15"
ORIGINAL_LIQUIDATION = 90.0
ATTACK_LIQUIDATION = 1.0


def _frappe_root() -> str:
	env = os.environ.get("FRAPPE_SOURCE")
	candidates = [env, "/tmp/frappe-v16.65.0"]
	for candidate in candidates:
		if candidate and os.path.isfile(os.path.join(candidate, "frappe", "permissions.py")):
			return candidate
	raise AssertionError(
		"Frappe 16 source is required to run the cash-advance permission tests. "
		"Clone tag v16.65.0 and set FRAPPE_SOURCE to that checkout."
	)


def _load_function(path: str, name: str):
	"""Execute one function from a framework file without importing that package."""
	import ast

	with open(path, encoding="utf-8") as handle:
		source = handle.read()
	tree = ast.parse(source)
	for node in tree.body:
		if isinstance(node, ast.FunctionDef) and node.name == name:
			segment = ast.get_source_segment(source, node)
			namespace = {}
			exec(segment, namespace)
			return namespace[name]
	raise AssertionError(f"{name} not found in {path}")


def _load_functions(module_name: str, path: str, names: set[str], namespace: dict):
	"""Execute selected top-level functions from a framework file into ``namespace``."""
	import ast

	with open(path, encoding="utf-8") as handle:
		source = handle.read()
	tree = ast.parse(source)
	parts = []
	for node in tree.body:
		segment = ast.get_source_segment(source, node)
		if isinstance(node, ast.FunctionDef) and node.name in names:
			parts.append(segment)
		elif isinstance(node, ast.Assign):
			targets = [target.id for target in node.targets if isinstance(target, ast.Name)]
			if any(target in names for target in targets):
				parts.append(segment)
	module = types.ModuleType(module_name)
	module.__dict__.update(namespace)
	exec("\n\n".join(parts), module.__dict__)
	sys.modules[module_name] = module
	return module


def _load_module(name: str, path: str):
	spec = importlib.util.spec_from_file_location(name, path)
	module = importlib.util.module_from_spec(spec)
	sys.modules[name] = module
	spec.loader.exec_module(module)
	return module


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


class UpdateAfterSubmitError(Exception):
	pass


DENIED = (PermissionError, ValidationError, UpdateAfterSubmitError)


class DocStatus(int):
	def is_draft(self):
		return int(self) == 0

	def is_submitted(self):
		return int(self) == 1

	def is_cancelled(self):
		return int(self) == 2


def _cint(value, default=0):
	if value is None:
		return default
	try:
		return int(value)
	except Exception:
		try:
			return int(float(value))
		except Exception:
			return default


def _flt(value, precision=None, rounding_method=None):
	if value in (None, ""):
		return 0.0
	try:
		return float(value)
	except (TypeError, ValueError):
		return 0.0


def _cstr(value, encoding="utf-8"):
	if value is None:
		return ""
	return str(value)


class Memory:
	def __init__(self):
		self.rows = {
			"Employee": [
				_dict(name=EMP_SELF, user_id=ESS_USER),
				_dict(name=EMP_OTHER, user_id=OTHER_USER),
			],
			"User Permission": [],
			"Cash Advance": [],
			"Cash Advance Liquidation": [],
		}
		self.roles = {
			ESS_USER: ["Employee Self Service"],
			OTHER_USER: ["Employee Self Service"],
			PAYROLL_USER: ["Payroll Staff"],
		}

	def add_cash_advance(self, name, employee, amount, purpose, owner, docstatus=0, liquidations=None):
		parent = _dict(
			doctype="Cash Advance",
			name=name,
			employee=employee,
			employee_name=employee,
			amount=amount,
			purpose=purpose,
			owner=owner,
			docstatus=docstatus,
			type="Cash Advance",
			liquidations=[],
		)
		self.rows["Cash Advance"].append(parent)
		for index, row in enumerate(liquidations or [], start=1):
			child = _dict(
				doctype="Cash Advance Liquidation",
				name=f"{name}-L{index}",
				parent=name,
				parenttype="Cash Advance",
				parentfield="liquidations",
				idx=index,
				date=row["date"],
				amount=row["amount"],
				docstatus=docstatus,
			)
			parent.liquidations.append(child)
			self.rows["Cash Advance Liquidation"].append(child)
		return parent


class Framework:
	"""Run the app's cash-advance code through Frappe 16.65.0 permission checks."""

	def __init__(self, memory: Memory):
		self.memory = memory
		self.root = _frappe_root()
		self._install()
		self.permissions = sys.modules["frappe.permissions"]
		self.requires_owner_constraint = _load_function(
			os.path.join(self.root, "frappe", "model", "db_query.py"),
			"requires_owner_constraint",
		)

	def _install(self):
		frappe = types.ModuleType("frappe")
		frappe.__path__ = []
		sys.modules["frappe"] = frappe
		frappe._dict = _dict
		frappe.PermissionError = PermissionError
		frappe.ValidationError = ValidationError
		frappe.UpdateAfterSubmitError = UpdateAfterSubmitError
		frappe.flags = _dict()
		frappe.local = _dict(role_permissions={}, conf=_dict(developer_mode=0))
		frappe.session = _dict(user=ESS_USER)
		frappe.cache = _dict(hget=lambda *a, **k: None, hset=lambda *a, **k: None, hdel=lambda *a, **k: None)
		frappe.as_json = lambda data, indent=None: str(data)
		frappe.as_unicode = lambda value, encoding="utf-8": "" if value is None else str(value)
		frappe.bold = lambda value: str(value)
		frappe.whitelist = lambda *a, **k: (lambda fn: fn)
		frappe._ = lambda text, *args, **kwargs: text
		frappe.throw = self._throw
		frappe.msgprint = lambda *a, **k: None
		frappe.get_roles = self.get_roles
		frappe.get_hooks = self.get_hooks
		frappe.get_attr = self.get_attr
		frappe.call = self.call
		frappe.get_meta = self.get_meta
		frappe.is_table = lambda doctype: doctype == "Cash Advance Liquidation"
		frappe.get_system_settings = lambda key: 0
		frappe.get_all = self.get_all
		frappe.get_list = self.get_list
		frappe.db = _dict(
			get_value=self.db_get_value,
			escape=self.escape,
			exists=lambda *a, **k: False,
			get_descendants=lambda *a, **k: [],
			SQLError=type("SQLError", (Exception,), {}),
			is_table_missing=lambda exc: False,
		)
		utils = types.ModuleType("frappe.utils")
		utils.cint = _cint
		utils.cstr = _cstr
		utils.flt = _flt
		utils.getdate = lambda value: value
		utils.add_days = lambda value, days: value
		utils.get_datetime = lambda value: value
		utils.time_diff_in_hours = lambda end, start: 0
		sys.modules["frappe.utils"] = utils
		frappe.utils = utils
		share = types.ModuleType("frappe.share")
		share.get_shared = lambda *a, **k: []
		sys.modules["frappe.share"] = share
		frappe.share = share
		ptype = types.ModuleType("frappe.core.doctype.permission_type.permission_type")
		ptype.get_doctype_ptype_map = lambda: {}
		sys.modules["frappe.core.doctype.permission_type.permission_type"] = ptype
		qb = types.ModuleType("frappe.query_builder")
		qb.DocType = lambda name: name
		qb.Order = _dict()
		sys.modules["frappe.query_builder"] = qb
		document_mod = types.ModuleType("frappe.model.document")

		class Document:
			def __init__(self, *args, **kwargs):
				self.flags = _dict()

		document_mod.Document = Document
		sys.modules["frappe.model.document"] = document_mod
		model_mod = types.ModuleType("frappe.model")
		model_mod.table_fields = ("Table", "Table MultiSelect")
		sys.modules["frappe.model"] = model_mod
		core_utils = types.ModuleType("frappe.core.utils")
		core_utils.find = lambda seq, predicate: next((item for item in seq if predicate(item)), None)
		sys.modules["frappe.core.utils"] = core_utils
		linked = types.ModuleType("frappe.desk.form.linked_with")
		linked.get_linked_doctypes = lambda *a, **k: {}
		sys.modules["frappe.desk.form.linked_with"] = linked

		import frappe
		from frappe.utils import cint, cstr

		for package in (
			"frappe.core",
			"frappe.core.doctype",
			"frappe.core.doctype.user_permission",
			"frappe.core.doctype.permission_type",
		):
			if package not in sys.modules:
				pkg = types.ModuleType(package)
				pkg.__path__ = []
				sys.modules[package] = pkg

		_load_functions(
			"frappe.permissions",
			os.path.join(self.root, "frappe", "permissions.py"),
			{
				"std_rights",
				"rights",
				"print_has_permission_check_logs",
				"_debug_log",
				"has_permission",
				"get_doc_permissions",
				"get_role_permissions",
				"has_user_permission",
				"has_controller_permissions",
				"get_rights",
				"get_doc_name",
				"get_allowed_docs_for_doctype",
				"filter_allowed_docs_for_doctype",
				"push_perm_check_log",
			},
			{
				"__name__": "frappe.permissions",
				"copy": __import__("copy"),
				"functools": __import__("functools"),
				"frappe": frappe,
				"_": frappe._,
				"msgprint": frappe.msgprint,
				"cint": cint,
				"cstr": cstr,
				"get_doctype_ptype_map": lambda: {},
			},
		)
		_load_functions(
			"frappe.core.doctype.user_permission.user_permission",
			os.path.join(self.root, "frappe", "core", "doctype", "user_permission", "user_permission.py"),
			{"get_user_permissions"},
			{"__name__": "frappe.core.doctype.user_permission.user_permission", "frappe": frappe},
		)

	def _throw(self, message, exc=None, title=None, **kwargs):
		if exc is None:
			exc = ValidationError
		raise exc(str(message))

	def get_roles(self, user=None):
		user = user or sys.modules["frappe"].session.user
		# frappe.permissions.get_roles also adds All, Guest, and Desk User.
		return list(self.memory.roles.get(user, [])) + ["All", "Guest", "Desk User"]

	def get_attr(self, method):
		module_name, func_name = method.rsplit(".", 1)
		return getattr(importlib.import_module(module_name), func_name)

	def call(self, method, *args, **kwargs):
		if isinstance(method, str):
			method = self.get_attr(method)
		return method(*args, **kwargs)

	def get_hooks(self, hook=None, default=None, app_name=None):
		import phpayroll.hooks as app_hooks

		importlib.reload(app_hooks)
		hooks = {}

		def append_hook(target, key, value):
			if isinstance(value, dict):
				target.setdefault(key, {})
				for inner_key, inner_value in value.items():
					append_hook(target[key], inner_key, inner_value)
			else:
				target.setdefault(key, [])
				if not isinstance(value, list):
					value = [value]
				target[key].extend(value)

		for key, value in inspect.getmembers(app_hooks):
			if key.startswith("_") or isinstance(value, types.ModuleType | types.FunctionType | type):
				continue
			append_hook(hooks, key, value)
		if hook:
			if hook not in hooks:
				# Frappe always ships has_permission / permission_query_conditions /
				# doc_events as dicts. An app that does not add Cash Advance leaves
				# those maps empty rather than a list.
				if hook in ("has_permission", "permission_query_conditions", "doc_events"):
					return {}
				return [] if default is None else default
			return hooks[hook]
		return hooks

	def get_meta(self, doctype):
		if doctype == "Cash Advance":
			return self.cash_advance_meta()
		if doctype == "Cash Advance Liquidation":
			return _dict(
				name=doctype,
				istable=1,
				issingle=0,
				is_virtual=0,
				permissions=[],
				get_link_fields=lambda: [],
				get_field=lambda fieldname: None,
			)
		if doctype == "Employee":
			return _dict(name=doctype, is_nested_set=lambda: False, istable=0, issingle=0)
		return _dict(name=doctype, istable=0, issingle=0, is_virtual=0, permissions=[])

	def cash_advance_meta(self):
		import json

		path = os.path.join(
			os.path.dirname(__file__),
			"cash_advance.json",
		)
		with open(path, encoding="utf-8") as handle:
			data = json.load(handle)
		rights = (
			"select",
			"read",
			"write",
			"create",
			"delete",
			"submit",
			"cancel",
			"amend",
			"print",
			"email",
			"report",
			"import",
			"export",
			"share",
		)
		permissions = []
		for perm in data.get("permissions", []):
			row = _dict(permlevel=0, if_owner=0)
			for right in rights:
				row[right] = 1 if perm.get(right) else 0
			row.role = perm.get("role")
			row.permlevel = perm.get("permlevel", 0) or 0
			row.if_owner = 1 if perm.get("if_owner") else 0
			permissions.append(row)
		fields = {}
		for field in data.get("fields", []):
			row = _dict(field)
			row.ignore_user_permissions = 1 if field.get("ignore_user_permissions") else 0
			row.allow_on_submit = 1 if field.get("allow_on_submit") else 0
			row.parent = "Cash Advance"
			row.label = field.get("label") or field.get("fieldname")
			fields[field["fieldname"]] = row
		link_fields = [
			field
			for field in fields.values()
			if field.get("fieldtype") == "Link" and not field.get("ignore_user_permissions")
		]

		def get_field(fieldname):
			return fields.get(fieldname)

		def get_table_fields(include_computed=False):
			return [field for field in fields.values() if field.get("fieldtype") == "Table"]

		return _dict(
			name="Cash Advance",
			istable=0,
			issingle=0,
			is_virtual=0,
			is_submittable=1 if data.get("is_submittable") else 0,
			allow_import=0,
			permissions=permissions,
			get_link_fields=lambda: link_fields,
			get_field=get_field,
			get_table_fields=get_table_fields,
			fields=fields,
		)

	def escape(self, value, percent=False):
		if value is None:
			return "NULL"
		return "'" + str(value).replace("'", "''") + "'"

	def _matches(self, row, filters):
		for key, expected in (filters or {}).items():
			if row.get(key) != expected:
				return False
		return True

	def get_all(self, doctype, filters=None, fields=None, ignore_permissions=False, pluck=None, **kwargs):
		rows = [row for row in self.memory.rows.get(doctype, []) if self._matches(row, filters)]
		if pluck:
			return [row.get(pluck) for row in rows]
		if not fields or fields == "*":
			return [row.copy() for row in rows]
		out = []
		for row in rows:
			out.append(_dict({field: row.get(field) for field in fields}))
		return out

	def get_list(self, doctype, **kwargs):
		kwargs["ignore_permissions"] = False
		return self.get_all(doctype, **kwargs)

	def db_get_value(self, doctype, name, fieldname, as_dict=False, **kwargs):
		if isinstance(name, dict):
			rows = [row for row in self.memory.rows.get(doctype, []) if self._matches(row, name)]
			row = rows[0] if rows else None
		else:
			row = next((item for item in self.memory.rows.get(doctype, []) if item.get("name") == name), None)
		if row is None:
			return None
		if isinstance(fieldname, (list, tuple)):
			data = _dict({field: row.get(field) for field in fieldname})
			return data if as_dict else tuple(data[field] for field in fieldname)
		return row.get(fieldname)

	def document(self, row):
		meta = self.get_meta(row.get("doctype") or "Cash Advance")
		doc = _dict(row)
		doc.meta = meta
		doc.doctype = row.get("doctype") or "Cash Advance"
		doc.flags = _dict()
		children = list(row.get("liquidations") or [])

		def get_all_children(include_computed=False):
			return children

		doc.get_all_children = get_all_children
		return doc

	def has_permission(self, doctype, ptype="read", doc=None, user=None):
		user = user or ESS_USER
		sys.modules["frappe"].local.role_permissions = {}
		return bool(
			self.permissions.has_permission(
				doctype,
				ptype,
				doc=doc,
				user=user,
				print_logs=False,
			)
		)

	def list_for_user(self, user):
		"""List view / export query for Cash Advance, including amount and purpose."""
		meta = self.cash_advance_meta()
		sys.modules["frappe"].local.role_permissions = {}
		role_permissions = self.permissions.get_role_permissions(meta, user=user)
		rows = list(self.memory.rows["Cash Advance"])
		if self.requires_owner_constraint(role_permissions):
			rows = [row for row in rows if (row.get("owner") or "") == user]
		elif role_permissions.get("read") or role_permissions.get("select"):
			from frappe.core.doctype.user_permission.user_permission import get_user_permissions

			user_permissions = get_user_permissions(user)
			allowed = []
			for perm in user_permissions.get("Employee", []):
				if not perm.get("applicable_for") or perm.get("applicable_for") == "Cash Advance":
					allowed.append(perm.get("doc"))
			if allowed:
				rows = [row for row in rows if not row.get("employee") or row.get("employee") in allowed]
		condition = self.permission_query_condition(user)
		rows = self.apply_employee_condition(rows, condition)
		return rows

	def permission_query_condition(self, user):
		hooks = self.get_hooks("permission_query_conditions") or {}
		methods = list(hooks.get("Cash Advance", [])) + list(hooks.get("*", []))
		parts = []
		for method in methods:
			condition = self.call(self.get_attr(method), user, doctype="Cash Advance")
			if condition:
				parts.append(str(condition))
		return " and ".join(parts)

	def apply_employee_condition(self, rows, condition):
		if not condition:
			return rows
		import re

		if re.search(r"\b1\s*=\s*0\b", condition):
			return []
		match = re.search(r"employee`?\s*(?<!!)=+\s*'([^']*)'", condition)
		if not match:
			raise AssertionError(
				"permission_query_conditions for Cash Advance must restrict employee, got: " + condition
			)
		employee = match.group(1)
		return [row for row in rows if row.get("employee") == employee]

	def run_validate_hooks(self, doc):
		hooks = self.get_hooks("doc_events") or {}
		cash_hooks = hooks.get("Cash Advance", {})
		methods = cash_hooks.get("validate", []) if isinstance(cash_hooks, dict) else []
		for method in methods:
			self.call(method, doc, "validate")
		from phpayroll.ph_payroll.doctype.cash_advance.cash_advance import CashAdvance

		validate = getattr(CashAdvance, "validate", None)
		if validate and validate is not getattr(sys.modules["frappe.model.document"].Document, "validate", None):
			validate(doc)

	def save(self, user, name, changes):
		"""Save one cash advance the way ``Document._save`` authorizes that document.

		Permission and validate run on the candidate before the stored row changes,
		matching ``check_permission`` then ``_validate`` then ``db_update``.
		"""
		row = next(item for item in self.memory.rows["Cash Advance"] if item.name == name)
		candidate = _dict(row)
		candidate.liquidations = [_dict(child) for child in row.liquidations]
		for field, value in changes.items():
			if field == "liquidations":
				candidate.liquidations = [_dict(child) for child in value]
			else:
				candidate[field] = value
		doc = self.document(candidate)
		if not self.has_permission("Cash Advance", "write", doc, user):
			raise PermissionError("write")
		if int(row.docstatus) == 1 and int(candidate.docstatus) == 1:
			# document.py check_docstatus_transition requires submit to update a submitted doc.
			if not self.has_permission("Cash Advance", "submit", doc, user):
				raise PermissionError("submit")
			self._reject_locked_changes(candidate, row)
		self.run_validate_hooks(doc)
		if not self.has_permission("Cash Advance", "write", self.document(candidate), user):
			raise PermissionError("write")
		row.amount = candidate.amount
		row.purpose = candidate.purpose
		row.employee = candidate.employee
		row.docstatus = candidate.docstatus
		self._replace_liquidations(row, candidate.liquidations)
		return row

	def _replace_liquidations(self, row, value):
		self.memory.rows["Cash Advance Liquidation"] = [
			child for child in self.memory.rows["Cash Advance Liquidation"] if child.parent != row.name
		]
		children = []
		for index, child in enumerate(value, start=1):
			stored = _dict(child)
			stored.doctype = "Cash Advance Liquidation"
			stored.parent = row.name
			stored.parenttype = "Cash Advance"
			stored.parentfield = "liquidations"
			stored.idx = index
			stored.name = stored.get("name") or f"{row.name}-L{index}"
			stored.docstatus = row.docstatus
			children.append(stored)
			self.memory.rows["Cash Advance Liquidation"].append(stored)
		row.liquidations = children

	def _reject_locked_changes(self, row, previous):
		meta = self.cash_advance_meta()
		for field in ("amount", "purpose", "employee", "date"):
			df = meta.get_field(field)
			if df and not df.get("allow_on_submit") and row.get(field) != previous.get(field):
				raise UpdateAfterSubmitError(field)
		child_meta = json_fields("cash_advance_liquidation.json")
		for field in ("date", "amount"):
			df = child_meta.get(field) or {}
			for before, after in zip(previous.liquidations, row.liquidations):
				if not df.get("allow_on_submit") and before.get(field) != after.get(field):
					raise UpdateAfterSubmitError(field)

	def insert(self, user, employee, amount, purpose, liquidation_amount):
		doc = self.document(
			_dict(
				doctype="Cash Advance",
				name=None,
				employee=employee,
				amount=amount,
				purpose=purpose,
				owner=user,
				docstatus=0,
				liquidations=[],
			)
		)
		if not self.has_permission("Cash Advance", "create", doc, user):
			raise PermissionError("create")
		self.run_validate_hooks(doc)
		return self.memory.add_cash_advance(
			name=f"CA-NEW-{employee}",
			employee=employee,
			amount=amount,
			purpose=purpose,
			owner=user,
			docstatus=0,
			liquidations=[{"date": PAY_DATE, "amount": liquidation_amount}],
		)

	def payroll_deduction(self, employee):
		from phpayroll.ph_payroll.doctype.payroll_voucher.payroll_voucher import fetch_cash_advance
		from phpayroll.ph_payroll.earnings import cash_advance_for_date

		class Bucket:
			def __init__(self):
				self.deductions = []

			def append(self, table, values=None):
				row = _dict(values or {})
				getattr(self, table).append(row)
				return row

		voucher = Bucket()
		total = fetch_cash_advance(employee, PAY_DATE, voucher)
		other = Bucket()
		other_total = cash_advance_for_date(employee, PAY_DATE, other)
		return total, [row.amount for row in voucher.deductions], other_total, [
			row.amount for row in other.deductions
		]


def json_fields(filename):
	import json

	path = os.path.join(os.path.dirname(__file__), "..", "cash_advance_liquidation", filename)
	with open(path, encoding="utf-8") as handle:
		data = json.load(handle)
	return {field["fieldname"]: field for field in data.get("fields", [])}


def seed_memory():
	memory = Memory()
	memory.add_cash_advance(
		"CA-SELF",
		EMP_SELF,
		100,
		"clinic visit",
		owner="Administrator",
		docstatus=1,
		liquidations=[{"date": PAY_DATE, "amount": 40}],
	)
	memory.add_cash_advance(
		"CA-OTHER",
		EMP_OTHER,
		900,
		"coworker's travel advance",
		owner="Administrator",
		docstatus=0,
		liquidations=[{"date": PAY_DATE, "amount": ORIGINAL_LIQUIDATION}],
	)
	memory.add_cash_advance(
		"CA-OTHER-SUBMITTED",
		EMP_OTHER,
		500,
		"submitted coworker advance",
		owner="Administrator",
		docstatus=1,
		liquidations=[{"date": PAY_DATE, "amount": 55}],
	)
	memory.add_cash_advance(
		"CA-OWNED-OTHER",
		EMP_OTHER,
		700,
		"owned by the caller but another employee",
		owner=ESS_USER,
		docstatus=0,
		liquidations=[{"date": PAY_DATE, "amount": 15}],
	)
	return memory


class TestCashAdvanceSelfServiceAccess(unittest.TestCase):
	def setUp(self):
		self.memory = seed_memory()
		self.fw = Framework(self.memory)

	def test_list_hides_coworker_amount_and_purpose(self):
		rows = self.fw.list_for_user(ESS_USER)
		names = {row.name for row in rows}
		self.assertIn("CA-SELF", names)
		self.assertNotIn("CA-OTHER", names)
		self.assertNotIn("CA-OTHER-SUBMITTED", names)
		self.assertNotIn("CA-OWNED-OTHER", names)
		visible = {row.purpose for row in rows}
		self.assertNotIn("coworker's travel advance", visible)

	def test_get_denies_coworker_even_when_caller_owns_the_document(self):
		other = self.fw.document(self._row("CA-OTHER"))
		owned = self.fw.document(self._row("CA-OWNED-OTHER"))
		own = self.fw.document(self._row("CA-SELF"))
		self.assertTrue(self.fw.has_permission("Cash Advance", "read", own, ESS_USER))
		self.assertFalse(self.fw.has_permission("Cash Advance", "read", other, ESS_USER))
		self.assertFalse(self.fw.has_permission("Cash Advance", "read", owned, ESS_USER))
		self.assertFalse(self.fw.has_permission("Cash Advance", "write", other, ESS_USER))
		self.assertFalse(self.fw.has_permission("Cash Advance", "delete", other, ESS_USER))
		self.assertFalse(self.fw.has_permission("Cash Advance", "share", other, ESS_USER))

	def test_draft_liquidation_change_does_not_change_payroll_deduction(self):
		row = self._row("CA-OTHER")
		updated = [dict(child) for child in row.liquidations]
		updated[0]["amount"] = ATTACK_LIQUIDATION
		updated[0]["date"] = PAY_DATE
		rejected = False
		try:
			self.fw.save(ESS_USER, "CA-OTHER", {"liquidations": [_dict(updated[0])]})
		except DENIED:
			rejected = True
		total, deductions, other_total, other_deductions = self.fw.payroll_deduction(EMP_OTHER)
		self.assertTrue(
			rejected,
			f"self-service write was stored and payroll deducted {deductions} / {other_deductions}",
		)
		self.assertEqual(self._row("CA-OTHER").liquidations[0].amount, ORIGINAL_LIQUIDATION)
		total, deductions, other_total, other_deductions = self.fw.payroll_deduction(EMP_OTHER)
		unchanged = ORIGINAL_LIQUIDATION + 55 + 15
		self.assertEqual(total, unchanged)
		self.assertIn(ORIGINAL_LIQUIDATION, deductions)
		self.assertNotIn(ATTACK_LIQUIDATION, deductions)
		self.assertEqual(other_total, unchanged)
		self.assertNotIn(ATTACK_LIQUIDATION, other_deductions)

	def test_cannot_delete_coworker_liquidation_row(self):
		with self.assertRaises(DENIED):
			self.fw.save(ESS_USER, "CA-OTHER", {"liquidations": []})
		self.assertEqual(len(self._row("CA-OTHER").liquidations), 1)

	def test_cannot_create_cash_advance_for_another_employee(self):
		with self.assertRaises(DENIED):
			self.fw.insert(ESS_USER, EMP_OTHER, 250, "planted deduction", 250)
		names = [row.name for row in self.memory.rows["Cash Advance"]]
		self.assertNotIn(f"CA-NEW-{EMP_OTHER}", names)
		total, deductions, _, _ = self.fw.payroll_deduction(EMP_OTHER)
		self.assertNotIn(250, deductions)
		self.assertEqual(total, ORIGINAL_LIQUIDATION + 55 + 15)

	def test_submitted_liquidation_amount_and_date_stay_unchanged(self):
		row = self._row("CA-OTHER-SUBMITTED")
		updated = _dict(row.liquidations[0])
		updated.amount = ATTACK_LIQUIDATION
		updated.date = "2026-04-01"
		with self.assertRaises(DENIED):
			self.fw.save(ESS_USER, "CA-OTHER-SUBMITTED", {"liquidations": [updated]})
		self.assertEqual(self._row("CA-OTHER-SUBMITTED").liquidations[0].amount, 55)
		self.assertEqual(self._row("CA-OTHER-SUBMITTED").liquidations[0].date, PAY_DATE)

	def test_own_advance_created_by_payroll_remains_readable(self):
		own = self.fw.document(self._row("CA-SELF"))
		self.assertEqual(own.owner, "Administrator")
		self.assertTrue(self.fw.has_permission("Cash Advance", "read", own, ESS_USER))
		rows = self.fw.list_for_user(ESS_USER)
		self.assertIn("CA-SELF", {row.name for row in rows})

	def test_payroll_staff_can_still_read_every_cash_advance(self):
		rows = self.fw.list_for_user(PAYROLL_USER)
		self.assertEqual(
			{row.name for row in rows},
			{"CA-SELF", "CA-OTHER", "CA-OTHER-SUBMITTED", "CA-OWNED-OTHER"},
		)
		other = self.fw.document(self._row("CA-OTHER"))
		self.assertTrue(self.fw.has_permission("Cash Advance", "read", other, PAYROLL_USER))

	def test_employee_user_permission_still_blocks_other_employees(self):
		self.memory.rows["User Permission"].append(
			_dict(
				user=ESS_USER,
				allow="Employee",
				for_value=EMP_SELF,
				applicable_for=None,
				is_default=1,
				hide_descendants=0,
			)
		)
		other = self.fw.document(self._row("CA-OTHER"))
		own = self.fw.document(self._row("CA-SELF"))
		self.assertTrue(self.fw.has_permission("Cash Advance", "read", own, ESS_USER))
		self.assertFalse(self.fw.has_permission("Cash Advance", "read", other, ESS_USER))

	def test_authorized_document_is_not_a_grant_for_another_document(self):
		own = self._row("CA-SELF")
		self.assertTrue(self.fw.has_permission("Cash Advance", "read", self.fw.document(own), ESS_USER))
		updated = _dict(self._row("CA-OTHER").liquidations[0])
		updated.amount = ATTACK_LIQUIDATION
		with self.assertRaises(DENIED):
			self.fw.save(ESS_USER, "CA-OTHER", {"liquidations": [updated]})
		self.assertEqual(self._row("CA-OTHER").liquidations[0].amount, ORIGINAL_LIQUIDATION)
		self.assertEqual(self._row("CA-SELF").liquidations[0].amount, 40)

	def _row(self, name):
		return next(row for row in self.memory.rows["Cash Advance"] if row.name == name)


if __name__ == "__main__":
	unittest.main()
