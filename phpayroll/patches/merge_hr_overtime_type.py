# Copyright (c) 2026, Agilasoft Technologies Inc. and contributors
# For license information, please see license.txt

"""Merge HR module's Overtime Type with PH Payroll's version.

This patch ensures that the Overtime Type DocType is properly owned by
PH Payroll after schema sync, before the classification validation runs.

Execute: post_model_sync (after schema sync, before classification)
"""

from __future__ import unicode_literals

import frappe
from frappe import _


def execute():
	"""Claim Overtime Type ownership after schema sync.
	
	Runs in post_model_sync, after schema sync has loaded all DocType JSONs.
	This ensures ownership is correct before claim_canonical_payroll_schema
	validates it.
	"""
	
	print("PH Payroll: Starting merge_hr_overtime_type patch (post_model_sync)...")
	
	if not frappe.db.table_exists("DocType"):
		print("PH Payroll: DocType table does not exist, skipping")
		return
	
	# Check if Overtime Type exists
	if not frappe.db.exists("DocType", "Overtime Type"):
		print("PH Payroll: Overtime Type does not exist after schema sync")
		frappe.throw(_("Overtime Type DocType missing after schema sync"))
	
	# Get current owner
	current_module = frappe.db.get_value("DocType", "Overtime Type", "module")
	print(f"PH Payroll: Overtime Type currently owned by: {current_module}")
	
	if current_module == "PH Payroll":
		print("PH Payroll: Overtime Type already owned by PH Payroll")
		return
	
	# Claim ownership (no explicit commit - let Frappe handle transaction)
	try:
		rows_updated = frappe.db.sql(
			"""
			UPDATE `tabDocType`
			SET `module` = 'PH Payroll'
			WHERE `name` = 'Overtime Type' AND IFNULL(`module`, '') != 'PH Payroll'
			"""
		)
		
		# Verify within same transaction
		new_module = frappe.db.get_value("DocType", "Overtime Type", "module")
		if new_module != "PH Payroll":
			error_msg = f"Failed to claim Overtime Type ownership. Module is still '{new_module}' after update."
			print(f"PH Payroll: ❌ {error_msg}")
			frappe.throw(_(error_msg))
		
		print(f"PH Payroll: ✅ Successfully claimed Overtime Type (was '{current_module}')")
			
	except Exception as e:
		error_msg = f"Failed to claim Overtime Type: {str(e)}"
		print(f"PH Payroll: ❌ {error_msg}")
		frappe.log_error(title="phpayroll overtime type ownership claim failed", message=error_msg)
		raise
	
	print("PH Payroll: merge_hr_overtime_type patch completed")


if __name__ == "__main__":
	execute()
