# Role name field fix

Migrate failed with `MandatoryError: [Role, BIR Preparer]: role_name` because Role fixtures can carry the role identity in `name` while leaving the mandatory `role_name` field empty.

PH Payroll now copies `name` into `role_name` before Role validation, and backfills stored roles whose `role_name` is empty. Existing role names are preserved.

The ownership unit test now expects `merge_hr_overtime_type` ahead of `claim_canonical_payroll_schema`, and expects the role-name patch in `pre_model_sync`.
