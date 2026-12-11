# -*- coding: utf-8 -*-
# Copyright (c) 2026, Agilasoft Technologies Inc. and contributors
# For license information, please see license.txt

"""Verify PH Payroll migrations have run correctly in Frappe Cloud.

Run this from bench console:
    from phpayroll.scripts.verify_cloud_migration import verify_migration_status
    verify_migration_status()
"""

from __future__ import unicode_literals

import frappe
from frappe import _
from phpayroll.ph_payroll.payroll_ownership import (
    CANONICAL_MODULE,
    CANONICAL_PAYROLL_DOCTYPES,
    PAYROLL_VOUCHER_COLUMNS,
    PAYROLL_ITEM_COLUMNS,
    DEDUCTION_COLUMNS,
)


def verify_migration_status():
    """Verify that all migrations and patches have run correctly."""
    
    print("\n" + "="*80)
    print("PH Payroll Migration Status Verification")
    print("="*80 + "\n")
    
    issues = []
    
    # Check 1: Verify canonical DocType ownership
    print("1. Checking DocType ownership...")
    ownership_ok = True
    for name in CANONICAL_PAYROLL_DOCTYPES:
        if not frappe.db.exists("DocType", name):
            print(f"   ❌ DocType '{name}' does not exist")
            issues.append(f"DocType '{name}' missing")
            ownership_ok = False
            continue
        
        module = frappe.db.get_value("DocType", name, "module")
        if module != CANONICAL_MODULE:
            print(f"   ❌ DocType '{name}' owned by '{module}' (should be '{CANONICAL_MODULE}')")
            issues.append(f"DocType '{name}' has wrong owner: {module}")
            ownership_ok = False
        else:
            print(f"   ✓ DocType '{name}' correctly owned by '{CANONICAL_MODULE}'")
    
    if ownership_ok:
        print("   ✅ All DocTypes have correct ownership\n")
    else:
        print("   ⚠️  Some DocTypes have ownership issues\n")
    
    # Check 2: Verify required columns exist
    print("2. Checking required columns...")
    columns_ok = True
    
    for column in PAYROLL_VOUCHER_COLUMNS:
        if not frappe.db.has_column("Payroll Voucher", column):
            print(f"   ❌ Payroll Voucher missing column: {column}")
            issues.append(f"Payroll Voucher.{column} missing")
            columns_ok = False
        else:
            print(f"   ✓ Payroll Voucher.{column} exists")
    
    for column in PAYROLL_ITEM_COLUMNS:
        if not frappe.db.has_column("Payroll Item", column):
            print(f"   ❌ Payroll Item missing column: {column}")
            issues.append(f"Payroll Item.{column} missing")
            columns_ok = False
        else:
            print(f"   ✓ Payroll Item.{column} exists")
    
    for column in DEDUCTION_COLUMNS:
        if not frappe.db.has_column("Payroll Voucher Deductions", column):
            print(f"   ❌ Payroll Voucher Deductions missing column: {column}")
            issues.append(f"Payroll Voucher Deductions.{column} missing")
            columns_ok = False
        else:
            print(f"   ✓ Payroll Voucher Deductions.{column} exists")
    
    if columns_ok:
        print("   ✅ All required columns exist\n")
    else:
        print("   ⚠️  Some required columns are missing\n")
    
    # Check 3: Verify patches have been executed
    print("3. Checking patch execution...")
    patches_ok = True
    
    required_patches = [
        "phpayroll.patches.set_payroll_voucher_run_type_default",
        "phpayroll.patches.v1_0.remove_hr_workspaces",
        "phpayroll.patches.v1_0.set_computation_engine",
        "phpayroll.patches.v1_0.fix_statutory_report_links",
        "phpayroll.patches.v1_0.fix_report_section_indent",
        "phpayroll.patches.ensure_leave_types",
        "phpayroll.patches.backfill_payroll_holiday_rates",
        "phpayroll.patches.claim_canonical_payroll_schema",
    ]
    
    if frappe.db.table_exists("Patch Log"):
        for patch in required_patches:
            executed = frappe.db.exists("Patch Log", {"patch": patch})
            if executed:
                print(f"   ✓ Patch executed: {patch}")
            else:
                print(f"   ❌ Patch not executed: {patch}")
                issues.append(f"Patch not executed: {patch}")
                patches_ok = False
    else:
        print("   ⚠️  Patch Log table does not exist")
        patches_ok = False
    
    if patches_ok:
        print("   ✅ All patches have been executed\n")
    else:
        print("   ⚠️  Some patches have not been executed\n")
    
    # Check 4: Verify voucher classification
    print("4. Checking Payroll Voucher classification...")
    if frappe.db.has_column("Payroll Voucher", "run_type"):
        total_vouchers = frappe.db.count("Payroll Voucher")
        blank_run_type = frappe.db.count("Payroll Voucher", {"run_type": ["in", ["", None]]})
        review_vouchers = frappe.db.count("Payroll Voucher", {"run_type": "Review"})
        
        print(f"   Total vouchers: {total_vouchers}")
        print(f"   Vouchers with blank run_type: {blank_run_type}")
        print(f"   Vouchers needing Review: {review_vouchers}")
        
        if blank_run_type > 0:
            print(f"   ⚠️  {blank_run_type} vouchers have blank run_type")
            issues.append(f"{blank_run_type} vouchers with blank run_type")
        else:
            print("   ✅ All vouchers have run_type set\n")
    else:
        print("   ❌ run_type column does not exist")
        issues.append("run_type column missing")
    
    # Check 5: Verify hooks configuration
    print("5. Checking hooks configuration...")
    try:
        from phpayroll import hooks
        
        if hasattr(hooks, 'before_migrate'):
            print(f"   ✓ before_migrate hook configured: {hooks.before_migrate}")
        else:
            print("   ❌ before_migrate hook not configured")
            issues.append("before_migrate hook missing")
        
        if hasattr(hooks, 'after_migrate'):
            print(f"   ✓ after_migrate hook configured: {hooks.after_migrate}")
        else:
            print("   ❌ after_migrate hook not configured")
            issues.append("after_migrate hook missing")
        
        print("   ✅ Hooks configuration verified\n")
    except Exception as e:
        print(f"   ❌ Error checking hooks: {str(e)}")
        issues.append(f"Hooks check failed: {str(e)}")
    
    # Final summary
    print("="*80)
    if not issues:
        print("✅ VERIFICATION COMPLETE: All checks passed!")
        print("   The app migrations have been applied correctly.")
    else:
        print("⚠️  VERIFICATION COMPLETE: Issues found")
        print(f"\n   Total issues: {len(issues)}")
        print("\n   Issues:")
        for issue in issues:
            print(f"   - {issue}")
        print("\n   REMEDIATION:")
        print("   1. Run: bench --site [sitename] migrate")
        print("   2. Run: bench --site [sitename] clear-cache")
        print("   3. Restart the bench")
        print("   4. Run this verification again")
    
    print("="*80 + "\n")
    
    return {
        "passed": len(issues) == 0,
        "issues": issues
    }


def get_migration_summary():
    """Get a quick summary of migration status."""
    
    summary = {
        "app_version": None,
        "canonical_doctypes_ok": True,
        "required_columns_ok": True,
        "patches_executed": 0,
        "patches_pending": 0,
        "total_vouchers": 0,
        "blank_run_type": 0,
    }
    
    try:
        from phpayroll import __version__
        summary["app_version"] = __version__
    except:
        pass
    
    # Check DocType ownership
    for name in CANONICAL_PAYROLL_DOCTYPES:
        if frappe.db.exists("DocType", name):
            module = frappe.db.get_value("DocType", name, "module")
            if module != CANONICAL_MODULE:
                summary["canonical_doctypes_ok"] = False
                break
    
    # Check columns
    for column in PAYROLL_VOUCHER_COLUMNS:
        if not frappe.db.has_column("Payroll Voucher", column):
            summary["required_columns_ok"] = False
            break
    
    # Check vouchers
    if frappe.db.table_exists("Payroll Voucher"):
        summary["total_vouchers"] = frappe.db.count("Payroll Voucher")
        if frappe.db.has_column("Payroll Voucher", "run_type"):
            summary["blank_run_type"] = frappe.db.count("Payroll Voucher", {"run_type": ["in", ["", None]]})
    
    return summary
