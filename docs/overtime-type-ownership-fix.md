# Overtime Type Ownership Fix

## Problem

When migrating or installing PH Payroll alongside ERPNext, you may encounter this error:

```
frappe.exceptions.ValidationError: DocType Overtime Type is owned by HR. 
PH Payroll must own it before classification.
```

This occurs because:
1. The standard ERPNext HR module includes an "Overtime Type" DocType
2. PH Payroll also has its own "Overtime Type" DocType with Philippine-specific fields
3. During migration, PH Payroll needs to claim ownership of this DocType
4. The ownership claim must happen before the schema classification runs

## Solution Overview

The fix involves:
1. **Pre-migration ownership claim** - Run before schema sync
2. **Migration patch** - Automatically runs during `bench migrate`
3. **Manual fix script** - For immediate resolution if needed

## Automatic Fix (Recommended)

The fix is now integrated into the migration process:

1. **Update your app**:
   ```bash
   cd ~/frappe-bench/apps/phpayroll
   git pull
   ```

2. **Run migration**:
   ```bash
   cd ~/frappe-bench
   bench migrate
   ```

The migration will automatically:
- Claim ownership of Overtime Type from HR to PH Payroll (pre_model_sync)
- Verify ownership before running classification (post_model_sync)
- Preserve existing data and permissions

## Manual Fix (If Needed)

If you encounter the error before migration, run this:

```bash
cd ~/frappe-bench
bench execute phpayroll.scripts.fix_overtime_type_ownership.fix_ownership
```

This will:
1. ✅ Check current ownership status
2. ✅ Backup existing permissions
3. ✅ Change ownership from HR to PH Payroll
4. ✅ Verify the change
5. ✅ Show summary of changes

After running the manual fix, proceed with:
```bash
bench migrate
bench clear-cache
bench restart
```

## Check Status

To check the current status of Overtime Type ownership:

```bash
bench execute phpayroll.scripts.fix_overtime_type_ownership.show_status
```

This will display:
- Current module owner
- Field counts (standard and custom)
- Permission records
- Existing data records

## Technical Details

### Files Modified

1. **phpayroll/patches/merge_hr_overtime_type.py**
   - New migration patch
   - Runs in post_model_sync phase (after schema sync, before validation)
   - Claims ownership after schema sync completes

2. **phpayroll/patches.txt**
   - Added merge_hr_overtime_type to post_model_sync section

3. **phpayroll/ph_payroll/payroll_ownership.py**
   - Enhanced with in-transaction verification
   - Better error handling and logging
   - Removed explicit commits (let Frappe manage transactions)

4. **phpayroll/scripts/fix_overtime_type_ownership.py**
   - Manual fix script with status checking
   - Safe to run multiple times

### Migration Order

```
[before_migrate hook]
├── claim_module_ownership()
│   └── Claims all canonical payroll DocTypes including Overtime Type

[pre_model_sync patches]
├── set_payroll_voucher_run_type_default
├── remove_hr_workspaces
├── set_computation_engine
├── fix_statutory_report_links
├── fix_report_section_indent
├── ensure_leave_types
└── backfill_payroll_holiday_rates

[model_sync]
├── Frappe syncs all DocType schemas
├── Each app's JSON loaded (last app wins for 'module' field)
└── If HR's JSON loads last, ownership might revert to HR

[post_model_sync patches]
├── merge_hr_overtime_type ⭐ NEW
│   ├── Claims Overtime Type ownership (after schema sync)
│   ├── Ensures PH Payroll owns it before validation
│   └── Throws error if claim fails
└── claim_canonical_payroll_schema
    ├── _require_ownership() ✅ Now passes
    ├── Verifies Overtime Type owned by PH Payroll
    └── Classifies historical vouchers
```

## Verification

After migration, verify the fix:

```python
# In bench console:
import frappe
frappe.db.get_value("DocType", "Overtime Type", "module")
# Should return: 'PH Payroll'
```

Or use the status script:
```bash
bench execute phpayroll.scripts.fix_overtime_type_ownership.show_status
```

## Rollback (Not Recommended)

If you need to rollback (e.g., to use HR module's version):

```python
# In bench console:
import frappe
frappe.db.sql("""
    UPDATE `tabDocType`
    SET `module` = 'HR'
    WHERE `name` = 'Overtime Type'
""")
frappe.db.commit()
```

**Warning**: This will cause the validation error to return on next migration.

## Related Files

- **DocType Definition**: `phpayroll/ph_payroll/doctype/overtime_type/overtime_type.json`
- **Controller**: `phpayroll/ph_payroll/doctype/overtime_type/overtime_type.py`
- **Ownership Logic**: `phpayroll/ph_payroll/payroll_ownership.py`
- **Validation**: `phpayroll/patches/claim_canonical_payroll_schema.py`

## Support

If you continue to experience issues:

1. Check the migration logs: `~/frappe-bench/sites/[site-name]/logs/bench.log`
2. Run the status script to verify state
3. Try the manual fix script
4. Contact Agilasoft Technologies Inc. support

## Additional Notes

### Why PH Payroll Needs Ownership

PH Payroll's Overtime Type includes Philippine-specific features:
- **Code field**: Unique overtime type codes (REGOT, RDOT, etc.)
- **Rate field**: Multiplier rates (1.25, 1.30, 2.00, etc.)
- **Description field**: Clear labeling for payroll processing

These fields are required for:
- Philippine labor law compliance
- Payroll voucher generation
- Holiday and rest-day overtime calculations
- Statutory reporting (SSS, PhilHealth, BIR)

### Compatibility

- ✅ Works with ERPNext HR module
- ✅ Preserves existing Overtime Type records
- ✅ Maintains historical data integrity
- ✅ Compatible with HRMS app if installed
- ✅ No impact on other HR doctypes

## See Also

- [Belizzo Payroll Migration Guide](./belizzo-payroll-migration.md)
- [Recommended Additional Features](./recommended-additional-features.md)
- [Cloud Migration Verification](../phpayroll/scripts/verify_cloud_migration.py)
