# Copyright (c) 2026, Agilasoft Technologies Inc. and contributors
# For license information, please see license.txt

"""Keep Role.role_name filled when a fixture supplies only the document name.

Role is named from the mandatory ``role_name`` field. Some exported Role
fixtures, including BIR Preparer, BIR Reviewer, and BIR Approver, store the
role identity in ``name`` and omit ``role_name``. Saving those records raises
MandatoryError. Copy the name into ``role_name`` before validation.
"""

from __future__ import unicode_literals


def role_name_from_identity(role_name, name):
	"""Return the role name that should be stored.

	An existing role_name is kept. When it is missing, the document name is
	the role identity.
	"""
	if role_name:
		return role_name
	return name or role_name


def fill_role_name(doc, method=None):
	"""Set Role.role_name from the document name when the field is empty."""
	doc.role_name = role_name_from_identity(doc.get("role_name"), doc.get("name"))


def repair_missing_role_names():
	"""Backfill role_name on Role rows that were stored without it."""
	import frappe

	if not frappe.db.table_exists("Role"):
		return 0
	if not frappe.db.has_column("Role", "role_name"):
		return 0

	frappe.db.sql(
		"""
		UPDATE `tabRole`
		SET role_name = name
		WHERE IFNULL(role_name, '') = '' AND IFNULL(name, '') != ''
		"""
	)
	return 1
