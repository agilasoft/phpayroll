# -*- coding: utf-8 -*-
# Copyright (c) 2025, Agilasoft Technologies Inc. and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import frappe
from frappe import _
from frappe.model.document import Document

CASH_ADVANCE = "Cash Advance"
SELF_SERVICE_ROLE = "Employee Self Service"


class CashAdvance(Document):
	def validate(self):
		user = frappe.session.user
		if not is_limited_to_own_employee(user):
			return
		if not is_own_cash_advance(self, get_user_employee(user)):
			frappe.throw(
				_("You can only manage your own cash advances."),
				frappe.PermissionError,
			)


def is_limited_to_own_employee(user=None):
	"""True when the user reaches Cash Advance only through the self-service role."""
	user = user or frappe.session.user
	if user == "Administrator":
		return False
	roles = set(frappe.get_roles(user))
	if SELF_SERVICE_ROLE not in roles:
		return False
	for perm in frappe.get_meta(CASH_ADVANCE).permissions or []:
		if (
			perm.get("role") in roles
			and perm.get("role") != SELF_SERVICE_ROLE
			and not perm.get("permlevel")
			and perm.get("read")
			and not perm.get("if_owner")
		):
			return False
	return True


def is_own_cash_advance(doc, own_employee):
	"""Both the submitted and the stored employee must be the caller's own record."""
	if not own_employee or doc.get("employee") != own_employee:
		return False
	if doc.get("name"):
		stored = frappe.db.get_value(CASH_ADVANCE, doc.get("name"), ["name", "employee"], as_dict=True)
		if stored and stored.get("employee") != own_employee:
			return False
	return True


def get_user_employee(user=None):
	user = user or frappe.session.user
	return frappe.db.get_value("Employee", {"user_id": user}, "name")


def assert_can_access_employee(employee, user=None):
	user = user or frappe.session.user
	if is_limited_to_own_employee(user):
		own_employee = get_user_employee(user)
		if not own_employee or employee != own_employee:
			frappe.throw(_("Not permitted"), frappe.PermissionError)
	elif not frappe.has_permission(CASH_ADVANCE, "read", user=user):
		frappe.throw(_("Not permitted"), frappe.PermissionError)


def has_permission(doc, ptype=None, user=None, debug=False):
	user = user or frappe.session.user
	if not is_limited_to_own_employee(user):
		return True
	return is_own_cash_advance(doc, get_user_employee(user))


def get_permission_query_conditions(user=None, doctype=None):
	user = user or frappe.session.user
	if not is_limited_to_own_employee(user):
		return ""
	own_employee = get_user_employee(user)
	if not own_employee:
		return "1=0"
	return "`tabCash Advance`.`employee` = {0}".format(frappe.db.escape(own_employee))
