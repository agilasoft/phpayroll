# -*- coding: utf-8 -*-
# Copyright (c) 2025, Agilasoft Technologies Inc. and contributors
# For license information, please see license.txt

from __future__ import unicode_literals
import frappe
from frappe import _
from frappe.model.document import Document

DOCTYPE = "Official Business"
EMPLOYEE_ROLE = "Employee"


class OfficialBusiness(Document):
	def validate(self):
		self.validate_employee_access()

	def validate_employee_access(self):
		user = frappe.session.user
		if not is_limited_to_own_employee(user):
			return

		own_employees = get_user_employees(user)
		# The stored record decides who may edit it; the request may carry a rewritten employee.
		stored = self.get_doc_before_save()
		employees = [self.employee]
		if stored:
			employees.append(stored.employee)

		for employee in employees:
			if not employee or employee not in own_employees:
				frappe.throw(
					_("You can only create or edit Official Business records for your own employee."),
					frappe.PermissionError,
				)


def is_limited_to_own_employee(user=None):
	"""True when the user's only access to Official Business comes from the Employee role."""
	user = user or frappe.session.user
	if user == "Administrator":
		return False

	roles = set(frappe.get_roles(user))
	if EMPLOYEE_ROLE not in roles:
		return False

	wider_roles = {
		perm.role
		for perm in frappe.get_meta(DOCTYPE).permissions
		if perm.role != EMPLOYEE_ROLE
		and perm.get("read")
		and not perm.get("permlevel")
		and not perm.get("if_owner")
	}
	return not (roles & wider_roles)


def get_user_employees(user):
	return frappe.get_all("Employee", filters={"user_id": user}, pluck="name")


def has_permission(doc, ptype=None, user=None, debug=False):
	user = user or frappe.session.user
	if not is_limited_to_own_employee(user):
		return True

	employee = doc.get("employee")
	return bool(employee) and employee in get_user_employees(user)


def get_permission_query_conditions(user=None, doctype=None):
	user = user or frappe.session.user
	if not is_limited_to_own_employee(user):
		return ""

	employees = get_user_employees(user)
	if not employees:
		return "1=0"
	return "`tabOfficial Business`.`employee` in ({})".format(
		", ".join(frappe.db.escape(employee) for employee in employees)
	)
