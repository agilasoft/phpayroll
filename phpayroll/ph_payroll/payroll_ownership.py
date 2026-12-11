# Copyright (c) 2026, Agilasoft Technologies Inc. and contributors
# For license information, please see license.txt

"""Canonical ownership of payroll DocTypes shared with Belizzo.

PH Payroll owns the standard schema. Belizzo may supply a regular-payroll
provider, but it must not ship a second standard DocType of the same name.
Frappe DocType names are global, and a later app in the migrate order
overwrites the earlier app's metadata.
"""

from __future__ import unicode_literals

CANONICAL_MODULE = "PH Payroll"

# Standard DocTypes that exist in both applications. Payroll Run is Belizzo-only
# and is intentionally not in this list.
CANONICAL_PAYROLL_DOCTYPES = (
	"Holiday Type",
	"Leave",
	"Manual Payroll Entry",
	"Overtime Type",
	"Payroll Book",
	"Payroll Holiday",
	"Payroll Item",
	"Payroll Run Item",
	"Payroll Voucher",
	"Payroll Voucher Deductions",
	"SSS Table Item",
)

PAYROLL_VOUCHER_COLUMNS = (
	"run_type",
	"thirteenth_month_pay",
	"total_night_diff_pay",
)

PAYROLL_ITEM_COLUMNS = ("night_diff_pay",)

DEDUCTION_COLUMNS = ("amount",)

LEGACY_CONTROLLER_MODULE = "Belizzo"


def claim_module_ownership():
	"""Point shared DocTypes at PH Payroll before schema sync.

	Called from before_migrate. The column update does not touch `modified`,
	so it cannot make Frappe skip the canonical JSON import. Removing Belizzo's
	JSON is what stops the next app from writing the module back.
	"""
	import frappe

	print("PH Payroll: Starting claim_module_ownership (before_migrate)...")
	
	if not frappe.db.table_exists("DocType"):
		print("PH Payroll: DocType table does not exist yet, skipping ownership claim")
		return
	
	snapshot_standard_permissions()
	claimed_count = 0
	
	for name in CANONICAL_PAYROLL_DOCTYPES:
		if not frappe.db.exists("DocType", name):
			print(f"PH Payroll: DocType '{name}' does not exist yet")
			continue
		current = frappe.db.get_value("DocType", name, "module")
		if current == CANONICAL_MODULE:
			print(f"PH Payroll: DocType '{name}' already owned by {CANONICAL_MODULE}")
			continue
		try:
			frappe.db.sql(
				"""
				UPDATE `tabDocType`
				SET `module` = %s
				WHERE `name` = %s AND IFNULL(`module`, '') != %s
				""",
				(CANONICAL_MODULE, name, CANONICAL_MODULE),
			)
			# Commit immediately to ensure the change persists
			frappe.db.commit()
			
			# Verify the change
			verify_module = frappe.db.get_value("DocType", name, "module")
			if verify_module == CANONICAL_MODULE:
				print("PH Payroll: ✅ Claimed DocType '{0}' (was '{1}')".format(name, current))
				claimed_count += 1
			else:
				print(f"PH Payroll: ⚠️  Failed to verify claim for '{name}' - module is still '{verify_module}'")
		except Exception as e:
			print(f"PH Payroll: ❌ Failed to claim DocType '{name}': {str(e)}")
	
	if claimed_count > 0:
		print(f"PH Payroll: Successfully claimed {claimed_count} DocType(s)")
	else:
		print("PH Payroll: No DocTypes needed claiming")
	
	print("PH Payroll: claim_module_ownership completed")


def snapshot_standard_permissions():
	"""Remember DocPerm rows so a schema sync cannot swap role access."""
	import frappe

	snapshot = {}
	if not frappe.db.table_exists("DocPerm"):
		frappe.local.phpayroll_perm_snapshot = snapshot
		return snapshot
	for name in CANONICAL_PAYROLL_DOCTYPES:
		if not frappe.db.exists("DocType", name):
			continue
		rows = frappe.db.sql(
			"SELECT * FROM `tabDocPerm` WHERE parent = %s",
			name,
			as_dict=True,
		)
		snapshot[name] = rows
	frappe.local.phpayroll_perm_snapshot = snapshot
	return snapshot


def restore_standard_permissions():
	"""Put back the pre-sync DocPerm rows when the DocType already had some.

	A fresh install has no snapshot, so the canonical JSON permissions remain.
	An existing site keeps the roles it already had. This does not grant
	Payroll Staff, Payroll Supervisor, or Payroll Manager on its own.
	"""
	import frappe

	snapshot = getattr(frappe.local, "phpayroll_perm_snapshot", None) or {}
	if not snapshot:
		return {"restored": [], "skipped": "no snapshot"}
	restored = []
	for name, rows in snapshot.items():
		if not rows or not frappe.db.exists("DocType", name):
			continue
		frappe.db.sql("DELETE FROM `tabDocPerm` WHERE parent = %s", name)
		for row in rows:
			payload = {key: value for key, value in row.items() if key not in ("name", "creation", "modified", "modified_by", "owner")}
			payload["doctype"] = "DocPerm"
			payload["parent"] = name
			payload["parenttype"] = "DocType"
			payload["parentfield"] = "permissions"
			frappe.get_doc(payload).db_insert()
		restored.append(name)
	return {"restored": restored}
