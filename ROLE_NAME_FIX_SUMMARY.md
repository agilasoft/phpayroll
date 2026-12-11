# Role Name Field Fix - Implementation Summary

## Issue Resolved

**Error**: `frappe.exceptions.MandatoryError: [Role, BIR Preparer]: role_name`

**Root Cause**: Role records were created without the mandatory `role_name` field, causing validation errors during migration or when accessing roles.

## Implementation Complete ✅

### Files Created

1. **phpayroll/patches/fix_role_name_field.py**
   - Automatic migration patch
   - Runs in post_model_sync (early in sequence)
   - Finds and fixes all broken roles
   - Verifies and reports results

2. **phpayroll/scripts/fix_role_name_manually.py**
   - Manual diagnostic and fix script
   - Three main functions:
     * `show_broken_roles()` - Check which roles are affected
     * `fix_roles()` - Fix all broken roles immediately
     * `delete_broken_role(role_name)` - Remove unused broken roles

3. **docs/role-name-field-fix.md**
   - Complete documentation
   - Usage instructions
   - Prevention guidelines
   - Troubleshooting guide

### Files Modified

4. **phpayroll/patches.txt**
   - Added `phpayroll.patches.fix_role_name_field` to `[post_model_sync]`
   - Runs before other role-dependent patches

## Git Details

- **Branch**: `cursor/fix-role-name-field-7b11`
- **Commit**: `c23ba87`
- **PR**: [#39](https://github.com/agilasoft/phpayroll/pull/39)
- **Status**: Ready for review

## Usage Instructions

### Automatic Fix (Recommended)

```bash
# After PR is merged
cd ~/frappe-bench
git pull
bench migrate
```

### Manual Diagnostic (Check First)

```bash
# Check which roles are broken
bench execute phpayroll.scripts.fix_role_name_manually.show_broken_roles
```

This shows:
- Role names with missing `role_name`
- Creation and modification details
- Usage count (assignments, permissions)

### Manual Fix (Before Migration)

```bash
# Fix all broken roles immediately
bench execute phpayroll.scripts.fix_role_name_manually.fix_roles
```

This will:
1. Show all affected roles
2. Fix the `role_name` field
3. Verify each fix
4. Clear cache
5. Report summary

### Delete Unused Broken Role (Use with Caution)

```python
# In bench console only (interactive)
from phpayroll.scripts.fix_role_name_manually import delete_broken_role

# This will prompt for confirmation if the role is in use
delete_broken_role("BIR Preparer")
```

**Warning**: This deletes the role and all its references:
- Role record
- User assignments (Has Role)
- DocPerm permissions
- Custom DocPerm permissions

## Technical Approach

### The Problem

In Frappe, the Role DocType structure:
- `name` (primary key) - Unique identifier
- `role_name` (mandatory field) - Display name, usually same as `name`

Roles get broken when created without `role_name`:
1. Direct database inserts
2. API calls without proper validation
3. Manual database manipulation
4. Import from external systems

### The Solution

```sql
-- Find broken roles
SELECT name FROM tabRole WHERE IFNULL(role_name, '') = ''

-- Fix them
UPDATE tabRole 
SET role_name = name 
WHERE IFNULL(role_name, '') = ''

-- Verify
SELECT name, role_name FROM tabRole WHERE IFNULL(role_name, '') = ''
-- Should return empty
```

### Migration Flow

```
1. [before_migrate hook]
   └── claim_module_ownership()

2. [pre_model_sync patches]
   └── (existing patches run)

3. [model_sync]
   └── Frappe syncs DocType schemas

4. [post_model_sync patches]
   ├── fix_role_name_field ⭐ NEW
   │   ├── Find broken roles
   │   ├── Set role_name = name
   │   ├── Verify each fix
   │   └── Clear cache
   ├── merge_hr_overtime_type
   └── claim_canonical_payroll_schema
```

### Why Early in post_model_sync?

- Runs before other patches that might interact with roles
- Ensures role integrity for subsequent operations
- Prevents cascading errors in later patches

## Verification

After deployment, verify with:

```python
# In bench console
import frappe

# Check for broken roles (should be empty)
broken = frappe.db.sql("""
    SELECT name, role_name
    FROM `tabRole`
    WHERE IFNULL(role_name, '') = ''
""", as_dict=True)

print(f"Broken roles: {len(broken)}")
for role in broken:
    print(f"  - {role.name}")
```

Or use the script:

```bash
bench execute phpayroll.scripts.fix_role_name_manually.show_broken_roles
```

## Common Broken Roles

Based on the error report:
- **BIR Preparer** - Mentioned in the error
- Other manually created roles may be affected

## Benefits

✅ **Automatic**: Works during normal migration  
✅ **Safe**: Preserves role assignments and permissions  
✅ **Verifiable**: Detailed diagnostic tools  
✅ **Documented**: Complete guide and troubleshooting  
✅ **Recoverable**: Manual fix option available  
✅ **Transparent**: Detailed logging and reporting  
✅ **Preventative**: Guidelines to avoid future issues  

## Prevention Guidelines

### DO:

```python
# ✅ Use Frappe API
role = frappe.get_doc({
    "doctype": "Role",
    "role_name": "My Role Name"
})
role.insert()

# ✅ Or use get_or_create
if not frappe.db.exists("Role", "My Role"):
    frappe.get_doc({
        "doctype": "Role",
        "role_name": "My Role"
    }).insert()
```

### DON'T:

```python
# ❌ Direct database insert
frappe.db.sql(
    "INSERT INTO tabRole (name) VALUES (%s)", 
    "My Role"
)

# ❌ API without role_name
frappe.get_doc({
    "doctype": "Role",
    "name": "My Role"  # Missing role_name!
}).insert()
```

## Troubleshooting

### Error persists after fix:

1. **Check if patch ran:**
   ```python
   frappe.db.exists("Patch Log", "phpayroll.patches.fix_role_name_field")
   ```

2. **Check patch log:**
   ```python
   frappe.db.get_value(
       "Patch Log",
       "phpayroll.patches.fix_role_name_field",
       ["modified", "traceback"]
   )
   ```

3. **Run manual fix:**
   ```bash
   bench execute phpayroll.scripts.fix_role_name_manually.fix_roles
   ```

4. **Clear caches:**
   ```bash
   bench clear-cache
   bench restart
   ```

### Specific role still broken:

```python
# Check role data
role_data = frappe.db.get_value("Role", "BIR Preparer", "*", as_dict=True)
print(role_data)

# If role_name is still empty, run fix again
from phpayroll.scripts.fix_role_name_manually import fix_roles
fix_roles()
```

### Need to recreate role:

```python
# 1. Backup usage
assignments = frappe.db.get_all(
    "Has Role",
    {"role": "BIR Preparer"},
    ["parent", "parenttype"]
)

permissions = frappe.db.get_all(
    "DocPerm",
    {"role": "BIR Preparer"},
    ["*"]
)

# 2. Delete broken role
from phpayroll.scripts.fix_role_name_manually import delete_broken_role
delete_broken_role("BIR Preparer")

# 3. Create new role
role = frappe.get_doc({
    "doctype": "Role",
    "role_name": "BIR Preparer"
})
role.insert()

# 4. Restore assignments
for assignment in assignments:
    doc = frappe.get_doc(assignment.parenttype, assignment.parent)
    doc.append("roles", {"role": "BIR Preparer"})
    doc.save()

# 5. Restore permissions (manual DocPerm creation)
# Note: Custom DocPerm should be handled separately
```

## Related Issues

- MandatoryError for role_name field
- Role validation errors during migration
- Access control issues after migration
- Follows up on Overtime Type ownership fix (#38)

## Next Steps

1. ✅ Code implemented
2. ✅ Diagnostic tools created
3. ✅ Documentation written
4. ✅ PR created (#39)
5. ⏳ Awaiting review
6. ⏳ Merge to master
7. ⏳ Deploy and verify

## Support

For issues or questions:
- Review documentation: `docs/role-name-field-fix.md`
- Run diagnostic script: `show_broken_roles()`
- Try manual fix: `fix_roles()`
- Check migration logs
- Contact: Agilasoft Technologies Inc.

---

**Date**: December 11, 2026  
**Author**: Cloud Agent  
**Repository**: agilasoft/phpayroll  
**PR**: #39  
**Related PR**: #38 (Overtime Type ownership fix)
