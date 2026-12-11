#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# Copyright (c) 2026, Agilasoft Technologies Inc. and contributors
# For license information, please see license.txt

"""Manual script to fix Overtime Type ownership issue.

Usage:
    bench execute phpayroll.scripts.fix_overtime_type_ownership.fix_ownership
    
Or from bench console:
    from phpayroll.scripts.fix_overtime_type_ownership import fix_ownership
    fix_ownership()
"""

from __future__ import unicode_literals

import frappe


def fix_ownership():
	"""Fix Overtime Type ownership issue manually."""
	
	print("\n" + "="*80)
	print("PH Payroll: Overtime Type Ownership Fix")
	print("="*80 + "\n")
	
	if not frappe.db.table_exists("DocType"):
		print("❌ DocType table does not exist. Database not initialized.")
		return {"success": False, "message": "DocType table missing"}
	
	if not frappe.db.exists("DocType", "Overtime Type"):
		print("❌ Overtime Type DocType does not exist.")
		return {"success": False, "message": "Overtime Type DocType missing"}
	
	# Get current state
	current_module = frappe.db.get_value("DocType", "Overtime Type", "module")
	print(f"Current owner: {current_module}")
	
	if current_module == "PH Payroll":
		print("✅ Overtime Type is already owned by PH Payroll. No action needed.")
		return {"success": True, "message": "Already owned by PH Payroll"}
	
	# Backup current permissions
	print("\nBacking up current permissions...")
	current_perms = frappe.db.sql(
		"SELECT * FROM `tabDocPerm` WHERE parent = 'Overtime Type'",
		as_dict=True
	)
	print(f"Found {len(current_perms)} permission records")
	
	# Update ownership
	print(f"\nChanging ownership from '{current_module}' to 'PH Payroll'...")
	try:
		frappe.db.sql(
			"""
			UPDATE `tabDocType`
			SET `module` = 'PH Payroll'
			WHERE `name` = 'Overtime Type'
			"""
		)
		print("✅ Ownership updated (commit on transaction end)")
	except Exception as e:
		print(f"❌ Failed to update ownership: {str(e)}")
		frappe.db.rollback()
		return {"success": False, "message": str(e)}
	
	# Verify the change
	new_module = frappe.db.get_value("DocType", "Overtime Type", "module")
	if new_module != "PH Payroll":
		print(f"❌ Verification failed. Module is still '{new_module}'")
		return {"success": False, "message": f"Module still {new_module}"}
	
	print(f"✅ Verified: Overtime Type is now owned by PH Payroll")
	
	# Check if we need to sync customizations
	print("\nChecking for custom fields...")
	custom_fields = frappe.db.sql(
		"""
		SELECT fieldname, label, fieldtype
		FROM `tabCustom Field`
		WHERE dt = 'Overtime Type'
		""",
		as_dict=True
	)
	
	if custom_fields:
		print(f"Found {len(custom_fields)} custom fields:")
		for cf in custom_fields:
			print(f"  - {cf.fieldname} ({cf.fieldtype}): {cf.label}")
	else:
		print("No custom fields found")
	
	# Summary
	print("\n" + "="*80)
	print("SUMMARY")
	print("="*80)
	print(f"✅ Overtime Type ownership changed from '{current_module}' to 'PH Payroll'")
	print(f"✅ {len(current_perms)} permission records preserved")
	print(f"✅ {len(custom_fields)} custom fields retained")
	print("\nNext steps:")
	print("1. Run: bench migrate")
	print("2. Clear cache: bench clear-cache")
	print("3. Restart: bench restart")
	print("="*80 + "\n")
	
	return {
		"success": True,
		"message": "Ownership fixed successfully",
		"previous_owner": current_module,
		"permissions_count": len(current_perms),
		"custom_fields_count": len(custom_fields)
	}


def show_status():
	"""Show current status of Overtime Type ownership."""
	
	print("\n" + "="*80)
	print("PH Payroll: Overtime Type Status")
	print("="*80 + "\n")
	
	if not frappe.db.exists("DocType", "Overtime Type"):
		print("❌ Overtime Type DocType does not exist")
		return
	
	# Get DocType info
	doctype_info = frappe.db.get_value(
		"DocType",
		"Overtime Type",
		["module", "creation", "modified", "modified_by", "owner"],
		as_dict=True
	)
	
	print("DocType Information:")
	print(f"  Module: {doctype_info.module}")
	print(f"  Created: {doctype_info.creation}")
	print(f"  Modified: {doctype_info.modified}")
	print(f"  Modified By: {doctype_info.modified_by}")
	print(f"  Owner: {doctype_info.owner}")
	
	# Get field count
	field_count = frappe.db.count("DocField", {"parent": "Overtime Type"})
	print(f"\n  Standard Fields: {field_count}")
	
	# Get custom field count
	custom_field_count = frappe.db.count("Custom Field", {"dt": "Overtime Type"})
	print(f"  Custom Fields: {custom_field_count}")
	
	# Get permission count
	perm_count = frappe.db.count("DocPerm", {"parent": "Overtime Type"})
	print(f"  Permissions: {perm_count}")
	
	# Check if records exist
	record_count = frappe.db.count("Overtime Type")
	print(f"\n  Records: {record_count}")
	
	if record_count > 0:
		print("\n  Sample Records:")
		records = frappe.db.get_all(
			"Overtime Type",
			fields=["name", "creation", "modified"],
			limit=5
		)
		for rec in records:
			print(f"    - {rec.name} (modified: {rec.modified})")
	
	print("\n" + "="*80 + "\n")


if __name__ == "__main__":
	# If run directly, show status
	show_status()
