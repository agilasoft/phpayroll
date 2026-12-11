#!/usr/bin/env python3
# -*- coding: utf-8 -*-
# Copyright (c) 2026, Agilasoft Technologies Inc. and contributors
# For license information, please see license.txt

"""Manual script to fix Role records with missing role_name field.

Usage:
    bench execute phpayroll.scripts.fix_role_name_manually.fix_roles
    
Or from bench console:
    from phpayroll.scripts.fix_role_name_manually import fix_roles, show_broken_roles
    show_broken_roles()  # Check which roles are affected
    fix_roles()          # Fix them
"""

from __future__ import unicode_literals

import frappe


def show_broken_roles():
	"""Show all roles with missing role_name field."""
	
	print("\n" + "="*80)
	print("Role Records with Missing role_name")
	print("="*80 + "\n")
	
	if not frappe.db.table_exists("tabRole"):
		print("❌ Role table does not exist")
		return []
	
	# Find roles with missing role_name
	broken_roles = frappe.db.sql(
		"""
		SELECT name, creation, modified, modified_by, owner
		FROM `tabRole`
		WHERE IFNULL(role_name, '') = ''
		""",
		as_dict=True
	)
	
	if not broken_roles:
		print("✅ No roles with missing role_name found")
		return []
	
	print(f"Found {len(broken_roles)} role(s) with missing role_name:\n")
	
	for role in broken_roles:
		print(f"  Name: {role.name}")
		print(f"    Created: {role.creation}")
		print(f"    Modified: {role.modified}")
		print(f"    Modified By: {role.modified_by}")
		print(f"    Owner: {role.owner}")
		
		# Check if this role is used anywhere
		perm_count = frappe.db.count("Has Role", {"role": role.name})
		docperm_count = frappe.db.count("DocPerm", {"role": role.name})
		custom_perm_count = frappe.db.count("Custom DocPerm", {"role": role.name})
		
		print(f"    Usage:")
		print(f"      - Has Role: {perm_count} assignment(s)")
		print(f"      - DocPerm: {docperm_count} permission(s)")
		print(f"      - Custom DocPerm: {custom_perm_count} custom permission(s)")
		print()
	
	print("="*80 + "\n")
	
	return broken_roles


def fix_roles():
	"""Fix all roles with missing role_name field."""
	
	print("\n" + "="*80)
	print("Fixing Role Records")
	print("="*80 + "\n")
	
	if not frappe.db.table_exists("tabRole"):
		print("❌ Role table does not exist")
		return {"success": False, "message": "Role table missing"}
	
	# Show what we're fixing
	broken_roles = show_broken_roles()
	
	if not broken_roles:
		return {"success": True, "message": "No roles need fixing", "fixed": 0}
	
	print("\nProceeding with fix...\n")
	
	fixed_count = 0
	errors = []
	
	for role in broken_roles:
		role_name = role.get("name")
		
		try:
			print(f"Fixing '{role_name}'...")
			
			# Update role_name to match name
			frappe.db.sql(
				"""
				UPDATE `tabRole`
				SET role_name = %s
				WHERE name = %s AND IFNULL(role_name, '') = ''
				""",
				(role_name, role_name)
			)
			
			# Verify
			updated_role_name = frappe.db.get_value("Role", role_name, "role_name")
			if updated_role_name == role_name:
				print(f"  ✅ Fixed '{role_name}'")
				fixed_count += 1
			else:
				msg = f"Verification failed - role_name is '{updated_role_name}'"
				print(f"  ⚠️  {msg}")
				errors.append(f"{role_name}: {msg}")
				
		except Exception as e:
			msg = str(e)
			print(f"  ❌ Error: {msg}")
			errors.append(f"{role_name}: {msg}")
			frappe.log_error(title=f"Fix role_name failed for {role_name}", message=msg)
	
	# Clear cache if we fixed anything
	if fixed_count > 0:
		print("\nClearing cache...")
		frappe.clear_cache()
	
	# Summary
	print("\n" + "="*80)
	print("SUMMARY")
	print("="*80)
	print(f"Roles checked: {len(broken_roles)}")
	print(f"Roles fixed: {fixed_count}")
	print(f"Errors: {len(errors)}")
	
	if errors:
		print("\nErrors encountered:")
		for error in errors:
			print(f"  - {error}")
	
	print("="*80 + "\n")
	
	return {
		"success": len(errors) == 0,
		"fixed": fixed_count,
		"errors": errors,
		"message": f"Fixed {fixed_count} role(s)" + (f", {len(errors)} error(s)" if errors else "")
	}


def delete_broken_role(role_name):
	"""Delete a specific broken role if it's not being used.
	
	WARNING: This will delete the role and all its assignments. Use with caution!
	"""
	
	print("\n" + "="*80)
	print(f"Deleting Broken Role: {role_name}")
	print("="*80 + "\n")
	
	if not frappe.db.exists("Role", role_name):
		print(f"❌ Role '{role_name}' does not exist")
		return {"success": False, "message": "Role not found"}
	
	# Check usage
	has_role_count = frappe.db.count("Has Role", {"role": role_name})
	docperm_count = frappe.db.count("DocPerm", {"role": role_name})
	custom_perm_count = frappe.db.count("Custom DocPerm", {"role": role_name})
	
	total_usage = has_role_count + docperm_count + custom_perm_count
	
	print(f"Role '{role_name}' usage:")
	print(f"  - Has Role assignments: {has_role_count}")
	print(f"  - DocPerm permissions: {docperm_count}")
	print(f"  - Custom DocPerm permissions: {custom_perm_count}")
	print(f"  - Total usage: {total_usage}")
	
	if total_usage > 0:
		print(f"\n⚠️  Warning: This role is being used in {total_usage} place(s)!")
		print("Deleting will remove all these assignments and permissions.")
		confirm = input("Type 'DELETE' to confirm deletion: ")
		if confirm != "DELETE":
			print("Cancelled.")
			return {"success": False, "message": "Deletion cancelled by user"}
	
	try:
		# Delete all references first
		if has_role_count > 0:
			frappe.db.sql("DELETE FROM `tabHas Role` WHERE role = %s", role_name)
			print(f"  ✅ Deleted {has_role_count} Has Role assignment(s)")
		
		if docperm_count > 0:
			frappe.db.sql("DELETE FROM `tabDocPerm` WHERE role = %s", role_name)
			print(f"  ✅ Deleted {docperm_count} DocPerm permission(s)")
		
		if custom_perm_count > 0:
			frappe.db.sql("DELETE FROM `tabCustom DocPerm` WHERE role = %s", role_name)
			print(f"  ✅ Deleted {custom_perm_count} Custom DocPerm permission(s)")
		
		# Delete the role itself
		frappe.db.sql("DELETE FROM `tabRole` WHERE name = %s", role_name)
		print(f"  ✅ Deleted role '{role_name}'")
		
		frappe.clear_cache()
		print("\n✅ Role deleted successfully")
		print("="*80 + "\n")
		
		return {"success": True, "message": f"Deleted role '{role_name}' and {total_usage} reference(s)"}
		
	except Exception as e:
		msg = str(e)
		print(f"\n❌ Error deleting role: {msg}")
		frappe.log_error(title=f"Delete broken role {role_name} failed", message=msg)
		frappe.db.rollback()
		print("="*80 + "\n")
		return {"success": False, "message": msg}


if __name__ == "__main__":
	# If run directly, show broken roles
	show_broken_roles()
