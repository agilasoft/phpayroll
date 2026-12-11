# Role Name Field Fix

## Problem

During migration or when accessing roles, you may encounter this error:

```
frappe.exceptions.MandatoryError: [Role, BIR Preparer]: role_name

[Role, BIR Preparer]: role_name
```

This occurs because:
1. Some Role records were created without the mandatory `role_name` field
2. The `role_name` field is required by the Role DocType
3. This can happen with manually created roles or during certain migration scenarios

## Solution Overview

The fix involves:
1. **Automatic Migration Patch** - Runs during `bench migrate`
2. **Manual Fix Script** - For immediate resolution
3. **Diagnostic Script** - To check which roles are affected

## Automatic Fix (Recommended)

The fix is integrated into the migration process:

```bash
cd ~/frappe-bench
bench migrate
```

The migration will automatically:
- Find all Role records with missing `role_name`
- Set `role_name` to match the `name` field
- Verify the fix
- Clear cache

## Manual Fix (If Needed Before Migration)

### Check which roles are affected:

```bash
bench execute phpayroll.scripts.fix_role_name_manually.show_broken_roles
```

This will display:
- Role names with missing `role_name`
- Creation and modification details
- Usage count (assignments, permissions)

### Fix the broken roles:

```bash
bench execute phpayroll.scripts.fix_role_name_manually.fix_roles
```

This will:
1. ✅ Show all affected roles
2. ✅ Fix the `role_name` field
3. ✅ Verify each fix
4. ✅ Clear cache
5. ✅ Report summary

### Delete unused broken roles (Use with Caution):

If a broken role is not being used and you want to remove it completely:

```bash
# In bench console only (interactive)
from phpayroll.scripts.fix_role_name_manually import delete_broken_role
delete_broken_role("BIR Preparer")  # Replace with actual role name
```

**Warning**: This will delete:
- The role record
- All user assignments to this role
- All DocPerm permissions for this role
- All Custom DocPerm permissions for this role

## Technical Details

### The Role DocType Structure

In Frappe, the Role DocType requires:
- `name` (primary key) - The unique identifier
- `role_name` (mandatory field) - Display name, usually same as `name`

### How Roles Get Broken

Roles can have missing `role_name` when:
1. Created via API without proper validation
2. Direct database inserts during migration
3. Import from external systems
4. Manual database manipulation

### Files Created

1. **phpayroll/patches/fix_role_name_field.py**
   - Automatic migration patch
   - Runs in `post_model_sync` phase
   - Fixes all broken roles at once

2. **phpayroll/patches.txt**
   - Added `phpayroll.patches.fix_role_name_field` to `[post_model_sync]`
   - Runs before other patches that might use roles

3. **phpayroll/scripts/fix_role_name_manually.py**
   - Manual diagnostic and fix script
   - Functions: `show_broken_roles()`, `fix_roles()`, `delete_broken_role()`

4. **docs/role-name-field-fix.md**
   - This documentation file

### Migration Order

```
[pre_model_sync patches]
├── (existing patches run)

[model_sync]
├── Frappe syncs all DocType schemas

[post_model_sync patches]
├── fix_role_name_field ⭐ NEW
│   ├── Finds roles with missing role_name
│   ├── Sets role_name = name
│   └── Verifies and clears cache
├── merge_hr_overtime_type
└── claim_canonical_payroll_schema
```

## Verification

After running the fix, verify with:

```python
# In bench console:
import frappe
frappe.db.sql("""
    SELECT name, role_name
    FROM `tabRole`
    WHERE IFNULL(role_name, '') = ''
""")
# Should return empty list: []
```

Or use the diagnostic script:

```bash
bench execute phpayroll.scripts.fix_role_name_manually.show_broken_roles
```

## Common Broken Roles

Based on the error report, these roles may be affected:
- BIR Preparer
- (Others may be found during diagnosis)

## Prevention

To prevent this issue in the future:

1. **Always use Frappe API to create roles:**
   ```python
   role = frappe.get_doc({
       "doctype": "Role",
       "role_name": "My Role Name"
   })
   role.insert()
   ```

2. **Never directly insert into tabRole:**
   ```python
   # DON'T DO THIS:
   frappe.db.sql("INSERT INTO tabRole (name) VALUES (%s)", "My Role")
   
   # DO THIS INSTEAD:
   frappe.get_doc({"doctype": "Role", "role_name": "My Role"}).insert()
   ```

3. **Use proper import tools** when migrating roles from other systems

## Troubleshooting

### Error persists after fix:

1. Check if the patch ran successfully:
   ```python
   frappe.db.exists("Patch Log", "phpayroll.patches.fix_role_name_field")
   ```

2. Check the patch log for errors:
   ```python
   frappe.db.get_value(
       "Patch Log", 
       "phpayroll.patches.fix_role_name_field",
       ["modified", "traceback"]
   )
   ```

3. Run the manual fix script:
   ```bash
   bench execute phpayroll.scripts.fix_role_name_manually.fix_roles
   ```

4. Clear all caches:
   ```bash
   bench clear-cache
   bench restart
   ```

### Role still has issues:

If a specific role continues to have problems:

1. Check the role's data:
   ```python
   frappe.db.get_value("Role", "BIR Preparer", "*", as_dict=True)
   ```

2. Try recreating the role:
   ```python
   # Backup usage first
   assignments = frappe.db.get_all(
       "Has Role", 
       {"role": "BIR Preparer"}, 
       ["parent", "parenttype"]
   )
   
   # Delete and recreate
   from phpayroll.scripts.fix_role_name_manually import delete_broken_role
   delete_broken_role("BIR Preparer")
   
   # Create new role
   role = frappe.get_doc({
       "doctype": "Role",
       "role_name": "BIR Preparer"
   })
   role.insert()
   
   # Restore assignments
   for assignment in assignments:
       doc = frappe.get_doc(assignment.parenttype, assignment.parent)
       doc.append("roles", {"role": "BIR Preparer"})
       doc.save()
   ```

## Related Issues

- MandatoryError for role_name field
- Role validation errors during migration
- Access control issues after migration

## See Also

- [Overtime Type Ownership Fix](./overtime-type-ownership-fix.md)
- [Belizzo Payroll Migration](./belizzo-payroll-migration.md)
- Frappe Role Documentation

## Support

If you continue to experience issues:

1. Check migration logs: `~/frappe-bench/sites/[site-name]/logs/bench.log`
2. Run the diagnostic script
3. Try the manual fix script
4. Contact Agilasoft Technologies Inc. support
