# Role name field fix

## Problem

Migrate can stop with:

```
frappe.exceptions.MandatoryError: [Role, BIR Preparer]: role_name
```

Role is named from the mandatory `role_name` field. The Role fixtures for BIR Preparer, BIR Reviewer, and BIR Approver store that identity in `name` and omit `role_name`. Saving the fixture then fails validation.

## Fix

PH Payroll fills `role_name` from the document name when the field is empty:

- `Role` `before_insert` and `before_validate` copy `name` into `role_name`.
- The `fix_role_name_field` patch, and `after_migrate`, backfill existing rows whose `role_name` is empty.
- An existing `role_name` is left unchanged.

After deploy:

```bash
bench migrate
```

To repair a site immediately:

```bash
bench execute phpayroll.scripts.fix_role_name_manually.fix_roles
```
