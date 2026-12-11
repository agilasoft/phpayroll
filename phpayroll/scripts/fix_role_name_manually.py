# Copyright (c) 2026, Agilasoft Technologies Inc. and contributors
# For license information, please see license.txt

"""Repair Role rows whose mandatory role_name is empty.

Usage:
    bench execute phpayroll.scripts.fix_role_name_manually.fix_roles
"""

from __future__ import unicode_literals


def show_broken_roles():
	import frappe

	if not frappe.db.table_exists("Role") or not frappe.db.has_column("Role", "role_name"):
		return []
	return frappe.db.sql(
		"""
		SELECT name, role_name
		FROM `tabRole`
		WHERE IFNULL(role_name, '') = ''
		""",
		as_dict=True,
	)


def fix_roles():
	from phpayroll.ph_payroll.role_hooks import repair_missing_role_names

	broken = show_broken_roles()
	repair_missing_role_names()
	return {"fixed": [row.name for row in broken], "remaining": show_broken_roles()}
