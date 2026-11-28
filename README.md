# Digital Tailoring Shop Management System

Flask + SQLAlchemy + SQLite + Jinja2 + Flask-SocketIO + Bootstrap 5 (CDN) + vanilla JavaScript.
Three role-based portals (Admin, Employee/Tailor, Customer) in one application.
Notifications are pushed live to the signed-in user's browser over WebSockets.

## 1. Run it (5 commands)

```bash
python -m venv venv
venv\Scripts\activate          # Windows   (Mac/Linux: source venv/bin/activate)
pip install -r requirements.txt
python seed.py                 # creates the database + demo data
python run.py                  # open http://127.0.0.1:5000
```

`python seed.py --reset` deletes everything and re-creates the demo data.
Bootstrap and icons load from a CDN, so the first page load needs internet.

## 2. Demo logins

These accounts are created only when `python seed.py` seeds an empty database. They are for local
development and are intentionally not shown on the public login page.

| Role | Username | Password |
|---|---|---|
| Admin (shop owner) | `admin` | `admin123` |
| Employee | `tailor1` / `tailor2` | `tailor123` |
| Customer | `cust1` (Men), `cust2` (Women), `cust3` (Child) | `cust123` |

Customers created by staff log in with **phone number / phone number** unless a
username and password were typed in the form.

## 3. Accounts, approvals, and sessions

Customers can create an account from the public homepage using an email, username, phone,
password, and measurement category. If a database has no administrator account, the homepage
also offers one-time shop-admin setup; after creating the account, the sign-in modal opens on the
homepage, and the setup option closes once an admin exists. Running `python seed.py` creates the
local demo admin (`admin` / `admin123`), so the one-time setup option is intentionally hidden in
that seeded development database. For production, provision the first admin through a trusted
installation process rather than leaving public setup available during normal operation.

Employee self-registration creates a disabled account; an admin must approve it from
**Admin → Employees** before the employee can sign in. Admin-created employees continue to be
active immediately.

Browser tabs in one profile intentionally share a login cookie. To test multiple
roles at once:

1. Open a browser profile and sign in as Admin.
2. Open or create a second browser profile and sign in as Employee.
3. Open or create a third browser profile and sign in as Customer.

Separate Chrome/Edge profiles have separate cookies. A regular profile and a
private window can also be used as two sessions, but all tabs within either one
share that session. Signing out in one tab signs that profile out; the other
profiles retain their own independent sessions.

## 4. Database update and backup

The app applies only additive schema updates on startup: it adds nullable account
email and measurement-request metadata columns when absent, and creates missing
tables such as order change requests. It does not drop tables, rewrite existing
records, or reset accounts, orders, customers, or measurement history.

Before deploying, make a copy of the SQLite database from PowerShell:

```powershell
$backup = ".\instance\tailoring-$((Get-Date).ToString('yyyyMMdd-HHmmss')).db"
Copy-Item .\instance\tailoring.db $backup
```

Keep the backup until you have confirmed the application starts and the existing
records are visible. Do not run `python seed.py --reset` on a database with real data.

## 5. Run the tests

```bash
python -m unittest tests.test_flow tests.test_pages tests.test_realtime -v
```
They use a temporary in-memory database and cover the core workflows, including
registration approval, access control, measurement and order requests, notifications,
real-time socket connections, soft delete, audit logs, foreign keys, and every existing
portal page.

## 6. Project structure

```
app/__init__.py        app factory (creates Flask, connects database, login, CSRF, blueprints)
app/models/            database tables (base.py = audit columns shared by ALL tables)
app/routes/            URL handlers grouped per area (auth, admin, employee, customer,
                       customers, orders, measurements, audit)
app/utils/             decorators (role check), audit logging, notification creation, image upload, helpers
app/realtime.py         authenticated WebSocket connections and post-commit notification delivery
app/templates/         Jinja2 pages (base.html = layout + sidebar; partials/macros.html = reusable parts)
app/static/            css, js, uploads (images are saved here, only the PATH is stored in the DB)
config.py  run.py  seed.py  tests/  docs/Project_Guide.docx
```
Read `docs/Project_Guide.docx` for a file-by-file explanation and viva notes.

## 7. Key design ideas

* **30 tables**, every table has `id, created_at, updated_at, created_by, updated_by, status,
  is_deleted, deleted_by, deleted_at` (inherited from `BaseModel`).
* **Measurements are versioned.** Saving or approving measurements always creates a new
  `Measurement` row (version 1, 2, 3 ...). Old versions are never changed.
* **Customer measurement requests** start as `PENDING_VERIFICATION`; only an employee/admin
  can approve them, which creates a new version.
* **Audit log**: one helper `log_action()` records actor, role, action, record, old and new
  values. The actor comes from the login session, never from form data.
* **Soft delete**: customers, orders and designs are flagged deleted, never removed.
* **Security**: hashed passwords, CSRF on every form, server-side role checks on every route,
  ownership checks (employee sees own orders, customer sees own data), image type/size/content checks.

## 8. Order status workflow

Status changes are enforced by the server and the order page only offers valid next steps:

* Pending → Assigned or On Hold
* Assigned → In Progress or On Hold
* In Progress → Quality Check or On Hold
* Quality Check → In Progress (rework), Ready for Pickup, or On Hold
* Ready for Pickup → Delivered or On Hold
* On Hold → the status recorded immediately before the hold
* Delivered is terminal

An employee can update only currently assigned orders; administrators can update any order.
The regression suite exercises all 49 source/target pairs for both an administrator and an
assigned employee, verifies the UI's offered choices, and checks customer and unassigned
employee requests are denied.

## 9. Production configuration and gallery samples

Local development continues to use the development settings. For production, set
`APP_ENV=production` and provide a random `SECRET_KEY` of at least 32 characters. Production
startup fails if the key is missing or too short, and forces session and remember cookies to
`Secure`, `HttpOnly`, and `SameSite=Lax`. Secure cookies require HTTPS; terminate HTTPS at a
trusted reverse proxy and use a production WSGI server rather than Flask's built-in server.
`python run.py` refuses to start the development server when production is selected.
The Socket.IO WSGI middleware supports WebSocket connections. The default in-memory event
manager is for a single application worker; configure a shared Socket.IO message queue before
running multiple workers so notifications reach clients connected to other workers.

PowerShell example (keep the generated key private and do not commit it):

```powershell
$env:APP_ENV = "production"
$env:SECRET_KEY = (python -c "import secrets; print(secrets.token_hex(32))")
# Configure your production WSGI server to serve run:app.
```

The demo gallery includes local sample images for the 14 seeded styles under
`app/static/images/styles/`, plus an extra children's outfit inspiration image. The three
original SVG illustrations under `app/static/images/designs/` remain as fallbacks for missing
or broken uploaded design images; see `app/static/images/designs/ATTRIBUTION.txt`.

## 10. Limitations

Payments, chat, SMS/WhatsApp, QR codes and inventory are not included. The structure
(separate models/routes/utils) lets you add them later. Uploaded images are served from
`static/uploads` with random file names (not guessable, but not login-protected).
If an order form has an error you must re-select the fabric pictures.
