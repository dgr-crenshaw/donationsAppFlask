# Donation Inventory Management System

Flask app for a donation inventory program. For setup and deployment, see [`docs/deployment.md`](docs/deployment.md).

Run locally from this directory after installing `requirements.txt` and setting a persistent `SECRET_KEY`:

```sh
flask --app app run
```

The app creates its SQLite schema on first use. `FACILITY_DB_PATH` selects the database file; otherwise it uses `facilityDB.db` beside `app.py`. Create the initial administrator with `python bootstrap_admin.py`.

Each drive should use a distinct database path and its own process/configuration. The current MVP does not provide cross-instance Super Admin access: `S` manages only the database for the instance where the account exists. Cross-drive access requires a shared identity store and tenant-aware data model.
