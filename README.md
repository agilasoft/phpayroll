## PH Payroll

Philippine Payroll

#### Frappe Cloud Deployment

When deploying to Frappe Cloud, ensure migrations run correctly:

```bash
# After deployment
bench --site [sitename] migrate
bench --site [sitename] clear-cache
```

To verify migrations have been applied:

```python
# From bench console
from phpayroll.scripts.verify_cloud_migration import verify_migration_status
verify_migration_status()
```

See [docs/frappe-cloud-deployment.md](docs/frappe-cloud-deployment.md) for detailed deployment and troubleshooting instructions.

## License

MIT