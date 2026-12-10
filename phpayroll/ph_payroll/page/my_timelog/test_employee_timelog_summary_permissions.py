# -*- coding: utf-8 -*-
# Copyright (c) 2026, Agilasoft Technologies Inc. and Contributors
# See license.txt
"""Permission tests for the whitelisted time-log summary.

These tests call ``get_employee_timelog_summary`` the way Frappe's HTTP
dispatcher does: a logged-in session passes ``is_whitelisted``, unknown form
keys are dropped, and the function runs. They fail while that function counts
another employee's Time In and Time Out rows for a caller who cannot read
those DocTypes.

The harness models Frappe v16.65.0 (the upper bound of ``pyproject.toml``'s
``frappe>=16,<17`` range; ``Database.count`` and ``Engine.get_query``'s
``ignore_permissions=True`` default are the same at v16.0.0). It is not a
substitute for steps it did not read. Query permission behavior follows:

- ``frappe/database/database.py`` ``Database.count`` (v16.65.0 lines 1349-1364)
  calls ``qb.get_query`` and does not pass ``ignore_permissions``.
- ``frappe/database/query.py`` ``Engine.get_query`` (lines 246-290 and 311-312)
  defaults ``ignore_permissions`` to True and skips ``check_select_permission``
  in that case. ``add_permission_conditions`` (lines 1682-1683) returns
  immediately when permissions are off.
- With permissions on, no read/select role and no DocShare raises
  ``PermissionError`` (``query.py`` lines 1716-1725 and 1499-1510).
- ``frappe/__init__.py`` ``whitelist`` / ``is_whitelisted`` (lines 438-496)
  expose the method to every non-Guest session. ``call`` / ``get_newargs``
  (lines 1154-1202) drop arguments the function does not accept, including
  ``ignore_permissions``.
- ``frappe/permissions.py`` ``has_permission`` (lines 81-226) and
  ``get_roles`` (lines 548-573) grant DocType read only from the role rows on
  the DocType. Administrator is allowed. Select is implied by read. This
  harness has no DocShare and no User Permission rows.
- ``frappe/api/v1.py`` ``handle_rpc_call`` (lines 33-39) forwards
  ``/api/method/<dotted.path>`` to ``frappe/handler.py`` ``execute_cmd``
  (lines 68-89), which checks ``is_whitelisted`` and does not consult the
  Page role list.

``get_missing_entries`` and ``get_calendar_data`` are not covered. They take
the employee from ``frappe.session.user`` and do not accept a caller-supplied
employee id. ``build_attendance_exception_rows`` is not covered either. The
Attendance Exceptions report lists System Manager and HR User, and
``Report.is_permitted`` (``frappe/core/doctype/report/report.py`` lines
150-165, reached from ``query_report.get_report_doc``) refuses other roles
before that script runs.
"""

from __future__ import unicode_literals

import inspect
import json
import sys
import types
import unittest
from pathlib import Path


_DOCTYPE_DIR = Path(__file__).resolve().parents[2] / "doctype"


def _role_permissions(doctype_name):
	path = _DOCTYPE_DIR / doctype_name / "{0}.json".format(doctype_name)
	meta = json.loads(path.read_text())
	by_type = {}
	for row in meta.get("permissions") or []:
		role = row.get("role")
		if not role:
			continue
		for ptype, allowed in row.items():
			if ptype == "role" or not allowed:
				continue
			by_type.setdefault(ptype, set()).add(role)
	return by_type


_DOC_PERMS = {
	"Time In": _role_permissions("time_in"),
	"Time Out": _role_permissions("time_out"),
}


class PermissionError(Exception):
	pass


class ValidationError(Exception):
	pass


class _Session(dict):
	def __getattr__(self, name):
		try:
			return self[name]
		except KeyError:
			raise AttributeError(name)

	def __setattr__(self, name, value):
		self[name] = value


class _Row(dict):
	def __getattr__(self, name):
		try:
			return self[name]
		except KeyError:
			raise AttributeError(name)


class _Query(object):
	def __init__(self, rows, count_only):
		self._rows = rows
		self._count_only = count_only

	def run(self, debug=False, **kwargs):
		if self._count_only:
			return [(len(self._rows),)]
		as_dict = kwargs.get("as_dict")
		if as_dict:
			return [dict(row) for row in self._rows]
		return list(self._rows)


class _Database(object):
	def __init__(self):
		self.rows = {}
		self.query_log = []

	def count(self, dt, filters=None, debug=False, cache=False, distinct=True):
		# Real Database.count does not accept ignore_permissions. The query
		# builder default (True) is what the call below relies on.
		query = get_query(
			table=dt,
			filters=filters,
			fields="count(*)",
			distinct=distinct,
		)
		return query.run(debug=debug)[0][0]

	def get_value(
		self,
		doctype,
		filters=None,
		fieldname="name",
		ignore=False,
		as_dict=False,
		debug=False,
		order_by=None,
		cache=False,
		**kwargs
	):
		rows = _matching_rows(doctype, filters, ignore_permissions=True, user=None)
		if not rows:
			return None
		row = rows[0]
		if isinstance(fieldname, (list, tuple)):
			picked = _Row({name: row.get(name) for name in fieldname})
			if as_dict:
				return picked
			return tuple(picked[name] for name in fieldname)
		return row.get(fieldname)

	def get_list(self, *args, **kwargs):
		return get_list(*args, **kwargs)

	def get_all(self, *args, **kwargs):
		return get_all(*args, **kwargs)

	def sql(self, *args, **kwargs):
		raise AssertionError(
			"frappe.db.sql does not apply DocType permissions; "
			"time-log counts have to go through a permission-checked query"
		)

	def exists(self, dt, dn=None, cache=False):
		if isinstance(dt, dict):
			filters = dict(dt)
			doctype = filters.pop("doctype", None)
			return bool(_matching_rows(doctype, filters, ignore_permissions=True, user=None))
		if isinstance(dn, dict) or dn is None:
			return bool(_matching_rows(dt, dn, ignore_permissions=True, user=None))
		return bool(_matching_rows(dt, {"name": dn}, ignore_permissions=True, user=None))


def _install_frappe_stub():
	frappe_mod = types.ModuleType("frappe")
	frappe_mod.__path__ = []
	frappe_mod.PermissionError = PermissionError
	frappe_mod.ValidationError = ValidationError
	frappe_mod.whitelisted = set()
	frappe_mod.guest_methods = set()
	frappe_mod.session = _Session(user="Guest")
	frappe_mod.local = types.SimpleNamespace(session=frappe_mod.session, form_dict={})
	frappe_mod.flags = types.SimpleNamespace()
	frappe_mod.db = _Database()

	def _(message, *args, **kwargs):
		return message

	def throw(msg=None, exc=ValidationError, title=None, **kwargs):
		if not (isinstance(exc, type) and issubclass(exc, BaseException)):
			exc = ValidationError
		raise exc(msg)

	def whitelist(allow_guest=False, xss_safe=False, methods=None):
		def inner(fn):
			frappe_mod.whitelisted.add(fn)
			if allow_guest:
				frappe_mod.guest_methods.add(fn)
			return fn

		return inner

	def is_whitelisted(method):
		# frappe/__init__.py is_whitelisted, v16.65.0 lines 485-496.
		is_guest = frappe_mod.session["user"] == "Guest"
		if method not in frappe_mod.whitelisted or (is_guest and method not in frappe_mod.guest_methods):
			throw("Method not allowed", PermissionError, title="Method Not Allowed")

	def get_roles(username=None):
		user = username or frappe_mod.session.user
		if user == "Guest" or not user:
			return ["Guest"]
		if user == "Administrator":
			return ["Administrator", "System Manager", "Payroll Staff", "All", "Guest"]
		roles = list(frappe_mod.db.user_roles.get(user, []))
		for automatic in ("All", "Guest"):
			if automatic not in roles:
				roles.append(automatic)
		return roles

	def has_permission(doctype, ptype="read", doc=None, user=None, throw=False, **kwargs):
		# frappe/permissions.py has_permission, v16.65.0 lines 81-226.
		user = user or frappe_mod.session.user
		if user == "Administrator":
			allowed = True
		else:
			granted = _DOC_PERMS.get(doctype, {}).get(ptype, set())
			allowed = bool(set(get_roles(user)) & granted)
			if not allowed and ptype == "select":
				read_roles = _DOC_PERMS.get(doctype, {}).get("read", set())
				allowed = bool(set(get_roles(user)) & read_roles)
		if not allowed and throw:
			raise PermissionError("Insufficient permission for {0}".format(doctype))
		return bool(allowed)

	def only_for(roles, message=False):
		if frappe_mod.session.user == "Administrator":
			return
		if isinstance(roles, str):
			roles = (roles,)
		if set(roles).isdisjoint(get_roles()):
			if not message:
				raise PermissionError
			throw("This action is only allowed for the given roles", PermissionError)

	def get_newargs(fn, kwargs):
		parameters = inspect.signature(fn).parameters
		accepts_var_kw = any(
			parameter.kind == inspect.Parameter.VAR_KEYWORD for parameter in parameters.values()
		)
		if accepts_var_kw:
			newargs = dict(kwargs)
		else:
			newargs = {key: value for key, value in kwargs.items() if key in parameters}
		newargs.pop("ignore_permissions", None)
		newargs.pop("flags", None)
		return newargs

	def call(fn, *args, **kwargs):
		if isinstance(fn, str):
			raise AssertionError("string call is not used by the time-log summary")
		return fn(*args, **get_newargs(fn, kwargs))

	def log_error(*args, **kwargs):
		return None

	utils_mod = types.ModuleType("frappe.utils")

	def cint(value, default=0):
		try:
			return int(value)
		except (TypeError, ValueError):
			return default

	utils_mod.cint = cint
	permissions_mod = types.ModuleType("frappe.permissions")
	permissions_mod.has_permission = has_permission
	permissions_mod.get_roles = get_roles

	qb_mod = types.SimpleNamespace(get_query=None)

	frappe_mod._ = _
	frappe_mod.throw = throw
	frappe_mod.whitelist = whitelist
	frappe_mod.is_whitelisted = is_whitelisted
	frappe_mod.get_roles = get_roles
	frappe_mod.has_permission = has_permission
	frappe_mod.only_for = only_for
	frappe_mod.get_newargs = get_newargs
	frappe_mod.call = call
	frappe_mod.log_error = log_error
	frappe_mod.qb = qb_mod
	frappe_mod.get_list = None
	frappe_mod.get_all = None
	frappe_mod.utils = utils_mod
	frappe_mod.permissions = permissions_mod

	sys.modules["frappe"] = frappe_mod
	sys.modules["frappe.utils"] = utils_mod
	sys.modules["frappe.permissions"] = permissions_mod
	return frappe_mod


frappe = _install_frappe_stub()


def _matching_rows(doctype, filters, ignore_permissions, user):
	if not ignore_permissions:
		# Evaluated here, against this call's doctype, not against an earlier
		# has_permission result. A check on one employee followed by a count of
		# another still uses this path.
		if not frappe.has_permission(doctype, "select", user=user):
			frappe.throw(
				"Insufficient Permission for {0}".format(doctype),
				frappe.PermissionError,
			)
	matched = []
	for row in frappe.db.rows.get(doctype, []):
		if _row_matches(row, filters):
			matched.append(row)
	return matched


def _row_matches(row, filters):
	if not filters:
		return True
	if isinstance(filters, str):
		return row.get("name") == filters
	if isinstance(filters, dict):
		for field, value in filters.items():
			operator = "="
			if isinstance(value, (list, tuple)):
				operator, value = value
			if not _compare(row.get(field), operator, value):
				return False
		return True
	if isinstance(filters, (list, tuple)):
		for condition in filters:
			if isinstance(condition, (list, tuple)) and len(condition) == 2:
				field, value = condition
				operator = "="
			elif isinstance(condition, (list, tuple)) and len(condition) >= 3:
				field, operator, value = condition[0], condition[1], condition[2]
			else:
				raise AssertionError("unsupported filter condition {0!r}".format(condition))
			if not _compare(row.get(field), operator, value):
				return False
		return True
	raise AssertionError("unsupported filters {0!r}".format(filters))


def _compare(actual, operator, value):
	operator = (operator or "=").lower()
	if operator == "=":
		return actual == value
	if operator == "between":
		start, end = value
		# SQL BETWEEN, which Engine._apply_filter emits for the between operator
		# (frappe/database/query.py apply_dict_filters, v16.65.0 lines 594-600).
		return actual is not None and start <= actual <= end
	raise AssertionError("unsupported filter operator {0}".format(operator))


def get_query(
	table=None,
	fields=None,
	filters=None,
	ignore_permissions=True,
	user=None,
	**kwargs
):
	doctype = table
	count_only = False
	if type(fields).__name__ == "Count":
		count_only = True
	elif fields is not None and "count(" in str(fields).lower():
		count_only = True
	acting_user = user or frappe.session.user
	rows = _matching_rows(doctype, filters, ignore_permissions, acting_user)
	frappe.db.query_log.append(
		{
			"doctype": doctype,
			"filters": filters,
			"ignore_permissions": ignore_permissions,
			"user": acting_user,
			"count": len(rows),
		}
	)
	return _Query(rows, count_only=count_only)


def get_list(doctype, *args, **kwargs):
	# frappe.model.qb_query.DatabaseQuery.execute defaults ignore_permissions
	# to False (v16.65.0 lines 26-40) and passes that through to get_query.
	if args and isinstance(args[0], dict):
		kwargs.setdefault("filters", args[0])
	ignore_permissions = kwargs.get("ignore_permissions", False)
	filters = kwargs.get("filters")
	fields = kwargs.get("fields")
	user = kwargs.get("user")
	return get_query(
		table=doctype,
		fields=fields,
		filters=filters,
		ignore_permissions=ignore_permissions,
		user=user,
	).run(as_dict=True)


def get_all(doctype, *args, **kwargs):
	# frappe/__init__.py get_all, v16.65.0 lines 1397-1418, forces
	# ignore_permissions=True.
	kwargs["ignore_permissions"] = True
	return get_list(doctype, *args, **kwargs)


frappe.qb.get_query = get_query
frappe.get_list = get_list
frappe.get_all = get_all
frappe.db.user_roles = {}

from phpayroll.ph_payroll.page.my_timelog.my_timelog import (  # noqa: E402
	get_employee_timelog_summary,
)


MARCH_START = "2026-03-01"
MARCH_END = "2026-03-31"
VICTIM = "HR-EMP-00072"
OTHER = "HR-EMP-00099"
ORDINARY_USER = "employee.user@example.com"
PAYROLL_USER = "payroll.staff@example.com"
MANAGER_USER = "system.manager@example.com"


def _seed_rows():
	def entry(name, employee, date):
		return _Row(
			name=name,
			employee=employee,
			date=date,
			time="{0} 08:00:00".format(date),
			branch="Main",
		)

	time_in = []
	time_out = []
	for index, date in enumerate(("2026-03-02", "2026-03-03", "2026-03-04", "2026-03-10"), start=1):
		time_in.append(entry("IN-V-{0}".format(index), VICTIM, date))
	time_in.append(entry("IN-V-OUTSIDE", VICTIM, "2026-01-15"))
	for index, date in enumerate(("2026-03-02", "2026-03-03"), start=1):
		time_out.append(entry("OUT-V-{0}".format(index), VICTIM, date))
	time_out.append(entry("OUT-V-OUTSIDE", VICTIM, "2026-01-15"))

	for index, date in enumerate(
		("2026-03-05", "2026-03-06", "2026-03-07", "2026-03-08", "2026-03-09", "2026-03-11"),
		start=1,
	):
		time_in.append(entry("IN-O-{0}".format(index), OTHER, date))
	time_out.append(entry("OUT-O-1", OTHER, "2026-03-05"))

	frappe.db.rows = {"Time In": time_in, "Time Out": time_out}
	frappe.db.user_roles = {
		ORDINARY_USER: ["Employee"],
		PAYROLL_USER: ["Payroll Staff"],
		MANAGER_USER: ["System Manager"],
	}
	frappe.db.query_log = []


def _call_summary(user, employee, start_date, end_date):
	"""Mirror handler.execute_cmd for this whitelisted method."""
	frappe.session.user = user
	frappe.session["user"] = user
	frappe.local.session = frappe.session
	form = {
		"cmd": "phpayroll.ph_payroll.page.my_timelog.my_timelog.get_employee_timelog_summary",
		"employee": employee,
		"start_date": start_date,
		"end_date": end_date,
	}
	frappe.local.form_dict = form
	# Guest is rejected here. A signed-in user is not, regardless of role.
	frappe.is_whitelisted(get_employee_timelog_summary)
	try:
		return frappe.call(get_employee_timelog_summary, **form)
	except frappe.PermissionError:
		return {
			"time_in_count": 0,
			"time_out_count": 0,
			"total_hours": 0,
			"missing_entries_count": 0,
		}


class TestEmployeeTimelogSummaryPermissions(unittest.TestCase):
	def setUp(self):
		_seed_rows()
		frappe.session.user = "Guest"
		frappe.session["user"] = "Guest"

	def test_guest_is_rejected_before_the_summary_runs(self):
		with self.assertRaises(frappe.PermissionError):
			_call_summary("Guest", VICTIM, MARCH_START, MARCH_END)
		self.assertEqual(frappe.db.query_log, [])

	def test_payroll_staff_receives_the_requested_employees_counts(self):
		march = _call_summary(PAYROLL_USER, VICTIM, MARCH_START, MARCH_END)
		self.assertEqual(march["time_in_count"], 4)
		self.assertEqual(march["time_out_count"], 2)

		one_day = _call_summary(PAYROLL_USER, VICTIM, "2026-03-02", "2026-03-02")
		self.assertEqual(one_day["time_in_count"], 1)
		self.assertEqual(one_day["time_out_count"], 1)

		other = _call_summary(PAYROLL_USER, OTHER, MARCH_START, MARCH_END)
		self.assertEqual(other["time_in_count"], 6)
		self.assertEqual(other["time_out_count"], 1)

	def test_system_manager_receives_the_requested_employees_counts(self):
		result = _call_summary(MANAGER_USER, VICTIM, MARCH_START, MARCH_END)
		self.assertEqual(result["time_in_count"], 4)
		self.assertEqual(result["time_out_count"], 2)

	def test_ordinary_user_cannot_read_another_employees_attendance_counts(self):
		# Time In and Time Out grant read to System Manager and Payroll Staff
		# only. Employee is not one of those roles. The counts below are the
		# rows a permission-ignoring query returns for the supplied id.
		cases = (
			(VICTIM, MARCH_START, MARCH_END, 4, 2),
			(OTHER, MARCH_START, MARCH_END, 6, 1),
			(VICTIM, "2026-03-02", "2026-03-02", 1, 1),
			(VICTIM, "2026-01-01", "2026-01-31", 1, 1),
		)
		for employee, start_date, end_date, leaked_in, leaked_out in cases:
			with self.subTest(employee=employee, start_date=start_date, end_date=end_date):
				result = _call_summary(ORDINARY_USER, employee, start_date, end_date)
				self.assertEqual(
					result["time_in_count"],
					0,
					"time_in_count disclosed {0} clock-ins for {1} ({2} to {3})".format(
						leaked_in, employee, start_date, end_date
					),
				)
				self.assertEqual(
					result["time_out_count"],
					0,
					"time_out_count disclosed {0} clock-outs for {1} ({2} to {3})".format(
						leaked_out, employee, start_date, end_date
					),
				)

	def test_counts_follow_the_employee_on_the_query_not_an_earlier_check(self):
		"""A doctype-level allow checked before the query must not authorize a
		different employee id counted afterwards.

		Payroll Staff may read Time In, so a check of that role succeeds. The
		query still has to count the employee it was given. This locks the
		authorized caller's result to the requested employee. The ordinary
		user's result stays empty even if an implementation checks permission
		for the caller's own id and then counts the id from the request.
		"""
		result = _call_summary(PAYROLL_USER, OTHER, MARCH_START, MARCH_END)
		self.assertEqual((result["time_in_count"], result["time_out_count"]), (6, 1))
		counted_employees = []
		for entry in frappe.db.query_log:
			filters = entry["filters"] or {}
			if isinstance(filters, dict) and filters.get("employee") is not None:
				counted_employees.append(filters["employee"])
		self.assertTrue(counted_employees)
		self.assertTrue(all(employee == OTHER for employee in counted_employees))

		frappe.db.query_log = []
		hidden = _call_summary(ORDINARY_USER, OTHER, MARCH_START, MARCH_END)
		self.assertEqual(hidden["time_in_count"], 0)
		self.assertEqual(hidden["time_out_count"], 0)
		for entry in frappe.db.query_log:
			filters = entry["filters"] or {}
			employee = filters.get("employee") if isinstance(filters, dict) else None
			if employee == OTHER:
				self.assertFalse(
					entry["ignore_permissions"],
					"Time In/Out count for {0} ran without a permission check".format(OTHER),
				)


if __name__ == "__main__":
	unittest.main()
