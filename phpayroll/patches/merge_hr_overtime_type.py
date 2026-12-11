# Copyright (c) 2026, Agilasoft Technologies Inc. and contributors
# For license information, please see license.txt

"""Merge HR module's Overtime Type with PH Payroll's version.

This patch ensures that the Overtime Type DocType is properly owned by
PH Payroll, merging any customizations from the HR module's version.

Execute: pre_model_sync or manually via bench execute
"""

from __future__ import unicode_literals

import frappe
from frappe import _


def execute():
	"""Claim Overtime Type ownership and merge customizations."""
	
	print("PH Payroll: Starting merge_hr_overtime_type patch...")
	
	if not frappe.db.table_exists("DocType"):
		print("PH Payroll: DocType table does not exist yet, skipping")
		return
	
	# Check if Overtime Type exists
	if not frappe.db.exists("DocType", "Overtime Type"):
		print("PH Payroll: Overtime Type does not exist yet, will be created by schema sync")
		return
	
	# Get current owner
	current_module = frappe.db.get_value("DocType", "Overtime Type", "module")
	print(f"PH Payroll: Overtime Type currently owned by: {current_module}")
	
	if current_module == "PH Payroll":
		print("PH Payroll: Overtime Type already owned by PH Payroll")
		return
	
	# Claim ownership
	try:
		frappe.db.sql(
			"""
			UPDATE `tabDocType`
			SET `module` = 'PH Payroll'
			WHERE `name` = 'Overtime Type' AND IFNULL(`module`, '') != 'PH Payroll'
			"""
		)
		frappe.db.commit()
		print(f"PH Payroll: ✅ Successfully claimed Overtime Type (was '{current_module}')")
		
		# Verify the change
		new_module = frappe.db.get_value("DocType", "Overtime Type", "module")
		if new_module == "PH Payroll":
			print("PH Payroll: ✅ Ownership verification passed")
		else:
			print(f"PH Payroll: ⚠️  Ownership verification failed - module is still '{new_module}'")
			
	except Exception as e:
		print(f"PH Payroll: ❌ Failed to claim Overtime Type: {str(e)}")
		frappe.log_error(title="phpayroll overtime type ownership claim failed")
		raise
	
	print("PH Payroll: merge_hr_overtime_type patch completed")


if __name__ == "__main__":
	execute()
