# Deployment and configuration

The app uses environment variables so each drive can have its own title, landing text, database, and mail credentials. See [`.env.example`](../.env.example) for the variable names.

## Linux host

1. Install Python 3.11 or newer and create a virtual environment in this directory.
2. Install dependencies with `pip install -r requirements.txt`.
3. Create a private persistent directory for the SQLite database and set `FACILITY_DB_PATH` to a file in it. The process user needs read and write access to that directory.
4. Set `SECRET_KEY` to a long random value, `SESSION_COOKIE_SECURE=1`, and configure the program, support email, and SMTP credentials. Keep secrets in the host's environment settings; do not commit them.
5. Run Gunicorn behind an HTTPS reverse proxy: `gunicorn --workers 2 --bind 127.0.0.1:8000 wsgi:app`.
6. Create the initial Super Admin by running `python bootstrap_admin.py` and following the prompts. Create a separate account in each independent database.

The app creates the required tables and adds audit/order fields to older MVP databases on first connection. Back up a live database before upgrading.

## Multiple independent drives

Run one service per drive with distinct `FACILITY_DB_PATH`, `PROGRAM_TITLE`, and `LANDING_CONTENT` values. Do not point independent drives at the same SQLite file.

## Access levels

`I` is Inventory Manager, `A` is Site Admin, and `S` is Super Admin. Site Admins manage users in their database. The current MVP has no shared identity service, so `S` does not confer access to other independent instances.

## Email

Set `MAIL_SERVER`, `MAIL_PORT`, `MAIL_USERNAME`, `MAIL_PASSWORD`, `MAIL_DEFAULT_SENDER`, and `SUPPORT_EMAIL`. SMTP must be reachable from the host. Invitation links use Flask external URL generation, so configure the HTTPS reverse proxy and host name.
