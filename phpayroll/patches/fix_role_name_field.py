# Copyright (c) 2026, Agilasoft Technologies Inc. and contributors
# For license information, please see license.txt

"""Fix Role records with missing role_name field.

Some Role records may have been created without the mandatory role_name field,
causing MandatoryError during migration or access. This patch backfills role_name
from the name field for any affected roles.

Execute: post_model_sync
"""

from __future__ import unicode_literals

import frappe
from frappe import _


def execute():
	"""Fix Role records where role_name is missing."""
	
	print("PH Payroll: Starting fix_role_name_field patch...")
	
	if not frappe.db.table_exists("tabRole"):
		print("PH Payroll: Role table does not exist, skipping")
		return
	
	# Find roles with missing role_name
	roles_to_fix = frappe.db.sql(
		"""
		SELECT name
		FROM `tabRole`
		WHERE IFNULL(role_name, '') = ''
		""",
		as_dict=True
	)
	
	if not roles_to_fix:
		print("PH Payroll: No roles with missing role_name found")
		return
	
	print(f"PH Payroll: Found {len(roles_to_fix)} role(s) with missing role_name")
	
	fixed_count = 0
	errors = []
	
	for role in roles_to_fix:
		role_name = role.get("name")
		print(f"PH Payroll: Fixing role '{role_name}'...")
		
		try:
			# Update role_name to match name
			frappe.db.sql(
				"""
				UPDATE `tabRole`
				SET role_name = %s
				WHERE name = %s AND IFNULL(role_name, '') = ''
				""",
				(role_name, role_name)
			)
			
			# Verify the fix
			updated_role_name = frappe.db.get_value("Role", role_name, "role_name")
			if updated_role_name == role_name:
				print(f"PH Payroll: ✅ Fixed role '{role_name}'")
				fixed_count += 1
			else:
				error_msg = f"Verification failed for role '{role_name}' - role_name is '{updated_role_name}'"
				print(f"PH Payroll: ⚠️  {error_msg}")
				errors.append(error_msg)
				
		except Exception as e:
			error_msg = f"Failed to fix role '{role_name}': {str(e)}"
			print(f"PH Payroll: ❌ {error_msg}")
			errors.append(error_msg)
	
	# Summary
	print(f"\nPH Payroll: fix_role_name_field patch completed")
	print(f"  Roles checked: {len(roles_to_fix)}")
	print(f"  Roles fixed: {fixed_count}")
	print(f"  Errors: {len(errors)}")
	
	if errors:
		for error in errors:
			print(f"    - {error}")
			frappe.log_error(title="phpayroll role_name fix failed", message=error)
	
	# If we fixed any roles, clear cache
	if fixed_count > 0:
		frappe.clear_cache()
		print("PH Payroll: Cache cleared")


if __name__ == "__main__":
	execute()
