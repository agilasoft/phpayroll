# Deploying PH Payroll to Frappe Cloud

This guide explains how to ensure PH Payroll changes are properly applied when deploying to Frappe Cloud.

## Common Issue: Changes Not Being Read

When deploying to Frappe Cloud, you may encounter situations where code changes don't seem to take effect. This is usually because:

1. **Migrations haven't run** - The database schema and patches need to be applied
2. **Cache isn't cleared** - Frappe caches DocType metadata and Python modules
3. **Bench wasn't restarted** - The application server needs to reload

## Deployment Steps

### 1. Push Changes to Repository

```bash
git add .
git commit -m "Your commit message"
git push origin master  # or your branch name
```

### 2. Update App on Frappe Cloud

In your Frappe Cloud dashboard:
1. Go to your site
2. Navigate to **Site Overview**
3. Click **Update** on the site
4. Select the apps to update (ensure phpayroll is checked)
5. Click **Update**

### 3. Run Migrations

After the update completes, run migrations:

```bash
# SSH into your Frappe Cloud site, then:
cd frappe-bench
bench --site [your-site-name] migrate
```

Watch for these log messages:
- ✅ `PH Payroll: Starting claim_module_ownership (before_migrate)...`
- ✅ `PH Payroll: Starting after_migrate hook...`
- ✅ `PH Payroll: Migration verification passed`

### 4. Clear Cache

```bash
bench --site [your-site-name] clear-cache
bench --site [your-site-name] clear-website-cache
```

### 5. Restart Bench

```bash
# If you have supervisor access
sudo supervisorctl restart all

# Or through Frappe Cloud dashboard
# Go to Site Overview → Actions → Restart
```

## Verifying Migrations

To verify that migrations have been applied correctly, run the verification script:

```python
# From bench console:
bench --site [your-site-name] console

# Then run:
from phpayroll.scripts.verify_cloud_migration import verify_migration_status
verify_migration_status()
```

This will check:
- ✅ DocType ownership (all canonical DocTypes owned by PH Payroll)
- ✅ Required columns exist (run_type, thirteenth_month_pay, etc.)
- ✅ Patches have been executed
- ✅ Payroll vouchers are properly classified
- ✅ Hooks are configured correctly

### Quick Status Check

For a quick summary without detailed output:

```python
from phpayroll.scripts.verify_cloud_migration import get_migration_summary
print(get_migration_summary())
```

## Troubleshooting

### Issue: "DocType owned by wrong module"

This means the `before_migrate` hook didn't run or failed.

**Solution:**
```bash
# Force run the ownership claim
bench --site [your-site-name] console

from phpayroll.ph_payroll.payroll_ownership import claim_module_ownership
claim_module_ownership()
frappe.db.commit()
exit()

# Then run migrate again
bench --site [your-site-name] migrate
```

### Issue: "Required columns are missing"

The schema sync didn't complete properly.

**Solution:**
```bash
# Force schema reload
bench --site [your-site-name] migrate --skip-search-index
bench --site [your-site-name] reload-doctype "Payroll Voucher"
bench --site [your-site-name] reload-doctype "Payroll Item"
bench --site [your-site-name] reload-doctype "Payroll Voucher Deductions"
```

### Issue: "Patches not executed"

The post_model_sync patch didn't run.

**Solution:**
```bash
# Check patch status
bench --site [your-site-name] console

import frappe
frappe.db.sql("""
    SELECT patch, executed
    FROM `tabPatch Log`
    WHERE patch LIKE '%phpayroll%'
    ORDER BY executed DESC
""")
```

If the patch `phpayroll.patches.claim_canonical_payroll_schema` is missing:
```bash
bench --site [your-site-name] migrate --skip-search-index
```

### Issue: Changes still not visible after migration

**Solution:**
1. Check that the correct branch is deployed
2. Verify file changes are present:
   ```bash
   ls -la apps/phpayroll/phpayroll/ph_payroll/
   cat apps/phpayroll/phpayroll/__init__.py
   ```
3. Clear Python cache:
   ```bash
   find apps/phpayroll -name "*.pyc" -delete
   find apps/phpayroll -name "__pycache__" -type d -exec rm -rf {} +
   ```
4. Restart bench

## Monitoring Logs

Watch the logs during migration:

```bash
# Real-time logs
tail -f logs/bench-start.log

# Or in Frappe Cloud dashboard
# Go to Site Overview → Logs
```

Look for these key indicators:
- `PH Payroll: Starting claim_module_ownership`
- `PH Payroll: Claimed DocType`
- `PH Payroll: after_migrate hook completed`
- `PH Payroll: Migration verification passed`

## Best Practices

1. **Always test locally first** - Run `bench migrate` on your local development site
2. **Check verification before deploying** - Run the verification script locally
3. **Schedule updates during low-traffic periods** - Migrations can lock tables briefly
4. **Keep backups** - Frappe Cloud creates automatic backups, but verify they exist
5. **Monitor after deployment** - Watch logs and test key functionality

## Getting Help

If issues persist after following this guide:

1. Run the verification script and save the output
2. Check the error logs: `bench --site [your-site-name] logs`
3. Review recent patches: Check `phpayroll/patches.txt`
4. Contact support with:
   - Verification script output
   - Error logs
   - Git commit hash deployed
   - Site name and Frappe Cloud account

## Summary Checklist

After each deployment:

- [ ] Code pushed to repository
- [ ] App updated on Frappe Cloud
- [ ] Migrations executed (`bench migrate`)
- [ ] Cache cleared (`bench clear-cache`)
- [ ] Bench restarted
- [ ] Verification script run successfully
- [ ] Key functionality tested
- [ ] No errors in logs
