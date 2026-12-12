# Copyright (c) 2026, Agilasoft Technologies Inc. and contributors
# For license information, please see license.txt

from __future__ import annotations

import frappe
from frappe import _
from frappe.utils import getdate

from phpayroll.ph_payroll.constants import PH_SALARY_STRUCTURE
from phpayroll.ph_payroll.doctype.ph_payroll_settings.ph_payroll_settings import PHPayrollSettings


def _structure_for(company):
	settings = PHPayrollSettings.get_settings(company)
	if settings and settings.default_salary_structure:
		return settings.default_salary_structure
	if frappe.db.exists("Salary Structure", PH_SALARY_STRUCTURE):
		return PH_SALARY_STRUCTURE
	return frappe.db.get_value("Salary Structure", {"is_active": "Yes", "company": company}, "name")


def _readable_employee(employee):
	doc = frappe.get_doc("Employee", employee)
	doc.check_permission("read")
	return doc


def _build_assignment(employee_doc, company, from_date):
	"""Return an authorized, unsaved Salary Structure Assignment, or None if not needed."""
	if not frappe.db.exists("DocType", "Salary Structure Assignment"):
		return None
	structure = _structure_for(company)
	if not structure:
		return None
	exists = frappe.db.exists(
		"Salary Structure Assignment",
		{"employee": employee_doc.name, "docstatus": 1, "from_date": ["<=", from_date]},
	)
	if exists:
		return None
	doc = frappe.new_doc("Salary Structure Assignment")
	doc.employee = employee_doc.name
	doc.salary_structure = structure
	doc.company = company
	doc.from_date = from_date
	doc.base = employee_doc.get("hourly_rate") or 0
	doc.flags.ignore_mandatory = True
	doc.check_permission("create")
	doc.check_permission("submit")
	return doc


def _submit_assignment(doc):
	doc.insert()
	try:
		doc.submit()
	except frappe.PermissionError:
		raise
	except Exception:
		pass


@frappe.whitelist()
def prepare_salary_slips(date_from, date_to, branch, company=None):
	"""Create draft Salary Slips for Active employees at a reporting branch."""
	from phpayroll.ph_payroll.engine import assert_hrms_payroll

	if not frappe.db.exists("DocType", "Salary Slip"):
		frappe.throw(_("Frappe HR is not installed. Install the hrms app to create Salary Slips."))
	company = company or frappe.defaults.get_user_default("Company")
	assert_hrms_payroll(company)
	employees = frappe.get_all(
		"Employee",
		filters={"status": "Active", "reporting_branch": branch},
		pluck="name",
	)
	planned = []
	for name in employees:
		employee = _readable_employee(name)
		use_company = employee.get("company") or company
		assignment = _build_assignment(employee, use_company, date_from)
		existing = frappe.db.get_value(
			"Salary Slip",
			{
				"employee": employee.name,
				"start_date": date_from,
				"end_date": date_to,
				"docstatus": ["<", 2],
			},
			"name",
		)
		if existing:
			slip = frappe.get_doc("Salary Slip", existing)
			slip.check_permission("write")
		else:
			slip = frappe.new_doc("Salary Slip")
			slip.employee = employee.name
			slip.company = use_company
			slip.start_date = date_from
			slip.end_date = date_to
			slip.posting_date = date_to
			structure = _structure_for(use_company)
			if structure:
				slip.salary_structure = structure
			slip.check_permission("create")
		planned.append((assignment, slip, bool(existing)))

	created = []
	for assignment, slip, is_existing in planned:
		if assignment:
			_submit_assignment(assignment)
		if is_existing:
			slip.save()
		else:
			slip.insert()
		created.append(slip.name)
	return {"created": created, "count": len(created)}


@frappe.whitelist()
def prepare_payroll_entry(payroll_entry):
	"""Ensure Salary Structure Assignments for employees on a Payroll Entry."""
	from phpayroll.ph_payroll.engine import assert_hrms_payroll

	entry = frappe.get_doc("Payroll Entry", payroll_entry)
	entry.check_permission("write")
	assert_hrms_payroll(entry.company)
	assignments = []
	for row in entry.get("employees") or []:
		employee = _readable_employee(row.employee)
		assignment = _build_assignment(employee, entry.company, entry.start_date)
		if assignment:
			assignments.append(assignment)
	for assignment in assignments:
		_submit_assignment(assignment)
	return {"ok": True}
