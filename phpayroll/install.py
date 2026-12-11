# Copyright (c) 2026, Agilasoft Technologies Inc. and contributors
# For license information, please see license.txt

import frappe


OPTIONAL_APPS = (
	("hrms", "Employee and Salary Slip"),
	("pdffiller", "fillable statutory PDFs"),
)


def after_install():
	_note_optional_apps()
	after_migrate()


def _note_optional_apps():
	installed = set(frappe.get_installed_apps())
	notes = [f"install {app} for {purpose}" for app, purpose in OPTIONAL_APPS if app not in installed]
	if not notes:
		return
	print("PH Payroll installed. Next: " + "; ".join(notes) + ". Then run bench migrate.")


def after_migrate():
	from frappe.modules.utils import sync_customizations

	from phpayroll.ph_payroll.hrms_setup import setup_hrms_overlay
	from phpayroll.ph_payroll.payroll_ownership import restore_standard_permissions

	print("PH Payroll: Starting after_migrate hook...")

	from phpayroll.ph_payroll.role_hooks import repair_missing_role_names

	repair_missing_role_names()
	print("PH Payroll: Role names repaired")

	restore_standard_permissions()
	print("PH Payroll: Permissions restored")

	try:
		sync_customizations("phpayroll")
		print("PH Payroll: Customizations synced")
	except Exception as e:
		print(f"PH Payroll: Custom field sync failed: {str(e)}")
		frappe.log_error(title="phpayroll custom field sync failed")
	
	setup_hrms_overlay()
	print("PH Payroll: HRMS overlay configured")
	
	try:
		from phpayroll.ph_payroll.statutory_reports.pdf_forms import sync_payroll_pdf_forms

		sync_payroll_pdf_forms()
		print("PH Payroll: PDF forms synced")
	except Exception as e:
		print(f"PH Payroll: PDF form sync failed: {str(e)}")
		frappe.log_error(title="phpayroll PDF form sync failed")
	
	# Verify critical components are in place
	_verify_migration_state()
	
	print("PH Payroll: after_migrate hook completed")


def _verify_migration_state():
	"""Quick verification that critical migrations have been applied."""
	from phpayroll.ph_payroll.payroll_ownership import CANONICAL_MODULE, CANONICAL_PAYROLL_DOCTYPES
	
	issues = []
	
	# Check a few key DocTypes
	key_doctypes = ["Payroll Voucher", "Payroll Item", "Payroll Voucher Deductions"]
	for name in key_doctypes:
		if not frappe.db.exists("DocType", name):
			issues.append(f"DocType '{name}' missing")
			continue
		
		module = frappe.db.get_value("DocType", name, "module")
		if module != CANONICAL_MODULE:
			issues.append(f"DocType '{name}' owned by '{module}' instead of '{CANONICAL_MODULE}'")
	
	# Check critical columns
	if frappe.db.table_exists("Payroll Voucher"):
		if not frappe.db.has_column("Payroll Voucher", "run_type"):
			issues.append("Payroll Voucher.run_type column missing")
	
	if issues:
		print("PH Payroll: ⚠️  Migration verification issues detected:")
		for issue in issues:
			print(f"  - {issue}")
		print("  Run: from phpayroll.scripts.verify_cloud_migration import verify_migration_status; verify_migration_status()")
	else:
		print("PH Payroll: ✅ Migration verification passed")
