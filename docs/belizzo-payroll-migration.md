# Belizzo and PH Payroll ownership migration

PH Payroll owns shared payroll DocTypes and the reusable Philippine payroll engine. Belizzo keeps POS, inventory, sales, incentives, cash advances, and company-specific regular payroll rules. Belizzo supplies those rules through `phpayroll_regular_payroll_provider`. It must not ship a second standard DocType with the same name.

Frappe DocType names are global. The two applications were defining the same tables. PH Payroll is installed before Belizzo, so Belizzo's older JSON was imported later and replaced the PH Payroll schema, including Run Type, 13th Month Pay, night differential, and the deductions child table. Changing install order, reloading one app, or adding Custom Fields does not survive the next `bench migrate`.

This document is the migration design and the deployment record for the source change. It is not approval to migrate production.

## Collision inventory

Eleven standard DocTypes are defined in both trees. Payroll Run exists only in Belizzo and stays there.

| DocType | PH module | Belizzo module | Schema difference that matters |
| --- | --- | --- | --- |
| Payroll Voucher | PH Payroll | Belizzo | PH adds `run_type`, `thirteenth_month_pay`, `total_night_diff_pay`, `deductions`, and names new documents `{employee}-{date_to}-{run_type}`. Belizzo names `{employee} {date_to}`. Permissions differ: Payroll Staff/Supervisor/Manager versus Belizzo Staff/Supervisor/Manager. |
| Payroll Item | PH Payroll | Belizzo | PH adds `night_diff_pay`. |
| Payroll Voucher Deductions | PH Payroll | Belizzo | PH adds `amount` and shows the existing columns in the grid. |
| Payroll Book | PH Payroll | Belizzo | Same fields. |
| Payroll Holiday | PH Payroll | Belizzo | Same fields. |
| Payroll Run Item | PH Payroll | Belizzo | Same fields. Child of Belizzo-owned Payroll Run. |
| Manual Payroll Entry | PH Payroll | Belizzo | Same fields. |
| Holiday Type | PH Payroll | Belizzo | Same fields. |
| Overtime Type | PH Payroll | Belizzo | Same fields. Role name on the read permission differs. |
| Leave | PH Payroll | Belizzo | PH uses a Link to Leave Type. Belizzo uses a Select of Sick, Vacation, and Magna Carta. |
| SSS Table Item | PH Payroll | Belizzo | Same fields. The parent SSS Table exists only in PH Payroll. |

No workflow, print format, or fixture in either repository owns these DocTypes. The live workflow (Computing, Completed, Accepted, Paid) is site data and is not in git. Belizzo workspaces still link to Payroll Voucher; they do not define it.

Direct controller paths:

- `belizzo.belizzo.doctype.payroll_voucher.payroll_voucher` remains as the regular-payroll adapter and the legacy whitelist.
- `phpayroll.ph_payroll.doctype.payroll_voucher.payroll_voucher` is the canonical controller after the DocType module is PH Payroll.

`Payroll Voucher.less_cash_advance` is labeled Deductions in PH Payroll and Cash Advance in Belizzo. The column is the same.

## Root cause

`bench migrate` calls `frappe.model.sync.sync_all`, which imports every installed app in order with `ignore_version=True`. For a shared DocType name, the last app to ship a JSON file wins. Belizzo shipped the older Payroll Voucher, so the live DocType module stayed Belizzo, the list script stayed Belizzo's Run Payroll action, and the PH Payroll fields never remained after migrate.

Frappe v16.65.0 deletes a standard DocType as an orphan only when no installed app still has its JSON. The PH Payroll JSON remains, so removing Belizzo's copy does not drop `tabPayroll Voucher` or its child tables. The framework comment on orphan DocType removal says the delete does not drop application data, but this migration does not rely on that path.

## Target ownership

- PH Payroll is installable with Frappe and ERPNext. HRMS is optional and is not required for Payroll Voucher or 13th month.
- Belizzo does not require PH Payroll for POS. Payroll screens require PH Payroll because the DocType JSON now lives there.
- Regular payroll on a Belizzo site calls `belizzo.belizzo.payroll_provider`. That provider calls the existing Belizzo `populate_items` and `update_manual_payroll_entries` functions, including Belizzo cash advance and manual adjustments.
- If that provider is registered and cannot be imported, regular payroll fails. It does not silently switch to the generic PH Payroll engine.
- 13th-month preview and generation always use PH Payroll. They read saved Payroll Item amounts. They do not refresh Employee pay rates and do not rerun attendance.
- Special payroll is a stored run type. There is no Special calculator. Regular recompute rejects it.

## What changed

Belizzo no longer contains JSON for the eleven DocTypes above. Python controllers that tests and the regular engine import are still in place. The Payroll Voucher list script in Belizzo no longer registers a list view. Payroll Run creates regular vouchers through the run-type-aware voucher helper, so a 13th-month voucher is not reused as a regular voucher.

PH Payroll:

- `before_migrate` points an existing shared DocType at module PH Payroll without changing `modified`.
- The same hook snapshots `tabDocPerm`. `after_migrate` restores that snapshot on every migrate, after schema sync, when the DocType already had permissions. Belizzo Staff, Supervisor, and Manager are not replaced by Payroll Staff, Supervisor, and Manager. A new site with no prior permissions keeps the PH Payroll JSON permissions. An administrator change made after a migrate is snapshotted on the next migrate and restored after sync. This does not grant any new role.
- `phpayroll.patches.claim_canonical_payroll_schema` is `[post_model_sync]`. The older `set_payroll_voucher_run_type_default` patch is unchanged and is not expected to run again.
- Preview 13th Month and Run 13th Month are on the PH Payroll list view.
- Print format `PH Payroll Voucher` renders a 13th-month payslip separately from a regular payslip.
- Statutory filing queries treat a blank `run_type` as Regular or Special and exclude `13th Month` and `Review`. The end-of-month contribution basis adds submitted Review basic pay for days that are not already on a submitted Regular, Special, or blank voucher. A Review voucher that crosses the cutoff contributes item basic outside the days already on the voucher being calculated. A Review item on a day that voucher already has is not added again. A Review voucher that only stores a header total keeps the share of that total for days outside the cutoff being calculated. Draft and cancelled Review rows are not included. An exact payroll lookup returns a submitted occupant before a draft, and a Regular draft before a Review draft. Submitted 13th-month pay is added to filing totals once, in the period that contains `date_to`, and is not added to basic pay or SSS, PhilHealth, or Pag-IBIG. Draft and cancelled vouchers are not included in filings.

`phpayroll/scripts/check_duplicate_payroll_doctypes.py` fails when Belizzo again ships one of the canonical DocType JSON files or a Payroll Voucher list-view registration. `.github/workflows/payroll-doctype-ownership.yml` runs that check and the unit tests.

## Canonical schema restored from PH Payroll

These are the existing PH Payroll definitions, not new field types.

Payroll Voucher:

- `run_type` Select: Regular, 13th Month, Special, Review. Default Regular. Required. Shown in the list and as a standard filter. `Review` means the migration could not classify the voucher. It is not regular pay and not a 13th-month payment.
- `thirteenth_month_pay` Currency, read only, shown in the list, visible when Run Type is 13th Month.
- `total_night_diff_pay` Currency, read only.
- `deductions_section` Section Break.
- `deductions` Table of Payroll Voucher Deductions.

Payroll Item:

- `night_diff_pay` Currency.

Payroll Voucher Deductions:

- `amount` Currency.

Existing rows keep their names. New Payroll Vouchers use `{employee}-{date_to}-{run_type}`. Downstream code that needs the run type reads `run_type` rather than parsing the name. Historical names such as `EMP 2026-11-30` stay valid.

## Migration patch

`phpayroll.patches.claim_canonical_payroll_schema` runs after model sync.

1. Restore the pre-sync DocPerm snapshot when one was taken in this process.
2. Require every canonical DocType to exist and to belong to PH Payroll.
3. Require `Payroll Voucher.deductions` to point at Payroll Voucher Deductions.
4. Require the physical columns listed above. If any column is missing, the patch throws and migrate fails.
5. Snapshot voucher counts, basic pay, overtime, holiday pay, incentive, cash advance, net pay, Payroll Item count, deduction count, deduction `amount` sum, and orphan deduction parents.
6. Classify each voucher. Update only `run_type`. A blank row can become Regular, 13th Month, Special, or Review. A row that schema sync already filled with the Regular default is corrected only when 13th-month or Special evidence contradicts it.
7. Compare the snapshot. Any change in counts or financial sums throws.
8. Print the classification summary, including every voucher left for review.

Classification:

- 13th Month, Special, or Review already stored: leave it.
- Regular already stored, with no 13th-month pay and no Special or 13th-month name: leave it. This covers historical regular payroll after the schema default fills the new column.
- Regular already stored, with 13th-month pay and no regular earnings, or a 13th-month name and no regular earnings: set 13th Month. A Special name and no 13th-month pay sets Special.
- Any other unsupported run type: rewrite it to Review and report it. The value is not left in place.
- Blank or defaulted Regular, with both 13th-month pay and regular earnings: set Review and report it. Do not treat it as Regular.
- Blank, with 13th-month pay and no regular earnings, or a 13th-month name and no regular earnings: set 13th Month.
- Blank, with a Special name and no 13th-month pay: set Special.
- Blank, with no 13th-month or Special evidence: set Regular. This is the historical Belizzo voucher. The previous production count was about 1,319 vouchers; that was an investigation figure, not a number this patch expects.
- A second run sees the stored run type and preserves it, including Review.

The patch does not rename, cancel, amend, recompute, or rebuild deductions from cash advances. Orphan deduction rows are reported and kept. Hidden `amount` values stay in the column once the DocField is restored.

## 13th-month calculation

Default basis is the Payroll Settings income list. Production is Basic Pay, with Include Special turned off. The patch and the preview do not change those settings.

For one employee and one employer:

- Submitted eligible basic earnings inside the accrual window, divided by 12, are the gross entitlement.
- Earnings are taken from Payroll Item dates, so a voucher that crosses a calendar year contributes only the days inside the window.
- Manual basic pay already stored on the item is included once. If the voucher header differs from the sum of items by more than one peso, the preview warns and still uses the items.
- A voucher with no items falls back to header basic pay and warns.
- Draft basic earnings are shown as a potential addition. They are not part of the payable amount.
- Cancelled vouchers and 13th-month vouchers are not part of the base.
- Special payroll is included only when Payroll Settings says so.
- Outstanding gross is the gross entitlement minus submitted 13th-month payments whose `date_to` falls in the entitlement year.
- The reporting branch chooses the payment group. Earnings from every branch of that employer are included. Earnings tagged with another branch company are excluded and block generation until someone reviews them.
- Separated employees with earnings are included and flagged. A prior 13th-month payment on a separated employee is flagged as possible final pay. The outstanding amount is still reduced by that payment.
- Employees with the same or reordered name inside one company are flagged, including a chain where A matches B and B matches C. They are not merged, and drafts are not created for them.
- Overlapping regular vouchers block generation for that employee.
- Another draft 13th-month voucher in the same year, for a different accrual period, blocks generation.
- A draft for the same accrual period is updated in place.
- A submitted voucher for the same accrual period is not replaced. If money remains, the preview says so. A further partial payment needs a later Accrual To, or an amendment of the submitted voucher. The entitlement year must be the year of Accrual To, because prior payments are matched on that year.
- When a same-period draft is no longer payable because the entitlement is settled or a submitted voucher already covers the period, generation sets that draft's 13th-month pay, tax, and net pay to zero. It does not delete the draft and does not touch a submitted voucher.
- Recompute of one voucher writes amounts only when the decision is to create or update a draft. A blocking warning leaves the voucher unchanged.
- Missing employed months are warnings. They do not invent earnings.
- Zero eligible earnings produce no voucher.

Currency is rounded half up to centavos. 100,000 / 12 is 8,333.33.

### Withholding

Presidential Decree No. 851 requires 13th-month pay of one twelfth of basic salary actually earned, including a proportional amount when employment ends. The National Internal Revenue Code exemption for 13th-month pay and other benefits, as amended by the TRAIN law (Republic Act No. 10963), is PHP 90,000. That exemption is not a maximum entitlement.

The ceiling used for withholding is PH Payroll Settings `thirteenth_month_cap` when it is greater than zero, otherwise 90,000. This migration does not change that field. Other benefits that are not 13th-month vouchers are not in the exemption pool. If those benefits exist, the taxable excess can be understated and must be reviewed before filing.

When income tax is disabled, or the withholding method is Manual Only, withholding is zero and a taxable excess is a warning. When income tax is enabled, withholding is the marginal annual tax on the excess. The year-to-date base is submitted regular and special taxable income plus taxable income already recognized on submitted 13th-month vouchers for that year. The tax table is the employee's annual tax table, then the Payroll Settings default, then the only active table. Several active tables and no default block that employee. Minimum-wage and tax-exempt flags produce zero withholding and a warning when an excess exists.

13th-month vouchers do not calculate SSS, PhilHealth, or Pag-IBIG. Those contributions are not due on 13th-month pay under the regular monthly tables used by this payroll.

## Permissions

Preview requires Payroll Voucher read. Generation requires Payroll Voucher create. A branch user permission is enforced. All-branch preview requires a Company, so employees of different employers are not combined, and it is rejected when the user is restricted to specific branches. Guest calls are rejected. A registered regular-payroll provider must supply both the line calculator and the run entry point. If that module cannot be loaded, regular payroll stops instead of using the generic engine.

Belizzo regular payroll still saves with `ignore_permissions` after a Payroll Voucher write check. Belizzo Staff has write but not create, and that is how regular runs already work. 13th-month generation does not use that bypass. Staff cannot generate 13th-month vouchers unless an administrator grants create. This migration does not grant that permission.

## Staging

Do this on a copy. Do not point it at production.

1. Back up the production database and the public and private files.
2. Record `bench version`, and the git revision of Frappe, ERPNext, PH Payroll, and Belizzo.
3. Restore the backup onto an isolated site. Confirm the site name from `sites/` rather than assuming one.
4. Count Payroll Voucher, Payroll Item, and Payroll Voucher Deductions. Record sums of basic pay, overtime, holiday pay, incentive, cash advance, tax, and net pay by `docstatus` and workflow state.
5. Record whether `run_type`, `thirteenth_month_pay`, `total_night_diff_pay`, `tabPayroll Item.night_diff_pay`, and `tabPayroll Voucher Deductions.amount` exist, and the non-null deduction amount sum.
6. Confirm deduction rows still point at a parent voucher. Keep orphans; do not delete them.
7. Install the PH Payroll and Belizzo revisions from this change together.
8. Run `bench --site <staging-site> migrate`.
9. Read the classification summary. Review every voucher it did not classify.
10. Run `python3 -m unittest phpayroll.ph_payroll.test_payroll_ownership` from the PH Payroll repo. On the staging bench, run the app tests that do not write production data.
11. Compare the financial snapshot with the post-migrate sums. They must match except for `run_type` on rows that were blank and unambiguous.
12. Run `bench --site <staging-site> migrate` again. The second run must preserve run types and amounts.
13. Open Payroll Voucher and run Preview 13th Month for 2026. Confirm the list refreshes only after Generate, and that preview creates no documents. Compare the result with the earlier read-only estimate (submitted basic about PHP 1,621,902.32 and entitlement about PHP 135,158.52). Explain differences from branch transfers, draft exclusion, prior payments, duplicate employees, and overlapping vouchers. Do not adjust the formula to force those old totals.
14. Confirm Belizzo Staff, Supervisor, and Manager still have the same DocPerm rows, and that workflow states on old vouchers are unchanged.
15. Generate is allowed only after that review. Generated vouchers must stay draft.

The unit tests in this repository were run without a Frappe site. They cover classification, entitlement math, and the ownership detector. They do not prove the staging migrate.

## Production

Stop before this list until staging is accepted.

1. Take a fresh database backup and a public and private file backup.
2. Record the same version and git revisions.
3. Put the site in maintenance mode.
4. Deploy both application revisions. Deploying only one of them leaves either the old overwrite or a missing provider.
5. Run `bench --site <site> migrate` once. Keep the log.
6. If the patch throws, stop. Do not continue with a partial classification. Restore the database if the migrate committed an earlier step.
7. Check the summary, permissions, workflow states, and a sample of submitted vouchers.
8. Enable the site. Ask payroll to preview 2026 before any generation.
9. Generation is a separate business approval. It creates drafts only.

## Rollback

Restoring the previous application code does not put back DocType metadata or `run_type` values after a successful migrate. Roll back by restoring the database and file backup taken immediately before migrate, then checking out the previous PH Payroll and Belizzo revisions together.

A code-only rollback while the new schema remains is unsafe: Belizzo's old JSON would be imported again and can overwrite PH Payroll fields on the next migrate.

`run_type` updates are the only document writes the patch intends. If a backup restore is impossible and the schema is healthy, a forward fix is to review the printed classification rather than to blank `run_type` again.

## Known limits

- Staging migrate was not executed in this change.
- Regular payroll equivalence was not re-run against production vouchers. Belizzo's provider is the same functions as before, with run-type filters added so a 13th-month voucher is not recomputed as regular payroll.
- Leave Type changes from Select to Link when PH Payroll's Leave JSON syncs. Stored values remain. The next save of a Leave needs a matching Leave Type. This migration does not rewrite Leave rows.
- Payroll Staff, Supervisor, and Manager are not granted on a site that already has DocPerm rows.
- Belizzo regular saves still bypass document permissions after a write check.
- Special payroll has no calculator.
- Duplicate detection matches normalized, reordered, and same first-and-last names. It does not fuzzy-match and it does not merge employees.
- The 90,000 exemption does not include non-13th-month benefits.
- The earlier 2026 preview totals are not approved payouts and are not test assertions.
- Concurrent generation is serialized with `SELECT ... FOR UPDATE` on the employee and a recheck of the accrual period. That lock was not executed against a database here.
- Payroll Run remains a Belizzo DocType. Its validate still creates regular vouchers. Those vouchers now go through the shared regular helper.
