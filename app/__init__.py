"""Application factory: creates the Flask app and connects all parts together."""
import os
from sqlalchemy import inspect, text

from flask import Flask, render_template, request
from flask_login import LoginManager, current_user
from flask_sqlalchemy import SQLAlchemy
from flask_socketio import SocketIO
from flask_wtf.csrf import CSRFProtect, generate_csrf
from markupsafe import Markup
from sqlalchemy import event
from sqlalchemy.engine import Engine

from config import Config, ProductionConfig


class TailoringFlask(Flask):
    def handle_exception(self, error):
        traceback = error.__traceback__
        while traceback:
            frame = traceback.tb_frame
            if (
                isinstance(error, ConnectionError)
                and frame.f_globals.get("__name__") == "engineio.async_drivers._websocket_wsgi"
                and frame.f_code.co_name == "__call__"
                and request.path.startswith("/socket.io/")
                and request.environ.get("HTTP_UPGRADE", "").lower() == "websocket"
                and "werkzeug.socket" in request.environ
            ):
                raise error.with_traceback(error.__traceback__)
            traceback = traceback.tb_next
        return super().handle_exception(error)


db = SQLAlchemy()
login_manager = LoginManager()
csrf = CSRFProtect()
socketio = SocketIO(async_mode="threading")


@event.listens_for(Engine, "connect")
def enable_sqlite_foreign_keys(dbapi_connection, _record):
    """SQLite ignores foreign keys unless we switch them on for every connection."""
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


def create_app(config_class=None):
    if config_class is None:
        config_class = (ProductionConfig if os.environ.get("APP_ENV", "").strip().lower() == "production"
                        else Config)
    app = TailoringFlask(__name__)
    app.config.from_object(config_class)
    app.config["STATIC_ASSET_VERSION"] = str(
        os.stat(os.path.join(app.static_folder, "css", "style.css")).st_mtime_ns
    )
    if app.config.get("APP_ENV") == "production":
        secret_key = app.config.get("SECRET_KEY")
        if not secret_key or secret_key == "dev-secret-change-me" or len(secret_key) < 32:
            raise RuntimeError("Production requires a SECRET_KEY of at least 32 characters.")
        app.config["SESSION_COOKIE_SECURE"] = True
        app.config["REMEMBER_COOKIE_SECURE"] = True
    os.makedirs(os.path.join(app.root_path, "..", "instance"), exist_ok=True)
    os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)

    db.init_app(app)
    csrf.init_app(app)
    socketio.init_app(app)
    login_manager.init_app(app)
    login_manager.login_view = "auth.login"
    login_manager.login_message_category = "warning"

    from app import models  # noqa: F401  (registers all tables)
    from app import realtime  # noqa: F401  (registers authenticated socket handlers)

    with app.app_context():
        inspector = inspect(db.engine)
        if "users" in inspector.get_table_names():
            user_columns = {column["name"] for column in inspector.get_columns("users")}
            if "email" not in user_columns:
                db.session.execute(text("ALTER TABLE users ADD COLUMN email VARCHAR(254)"))
                db.session.commit()
            db.session.execute(text(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_users_email "
                "ON users (email) WHERE email IS NOT NULL AND email != ''"
            ))
        if "measurement_requests" in inspector.get_table_names():
            request_columns = {column["name"] for column in inspector.get_columns("measurement_requests")}
            if "request_type" not in request_columns:
                db.session.execute(text(
                    "ALTER TABLE measurement_requests ADD COLUMN request_type VARCHAR(20) "
                    "NOT NULL DEFAULT 'NEW'"
                ))
            if "base_measurement_id" not in request_columns:
                db.session.execute(text(
                    "ALTER TABLE measurement_requests ADD COLUMN base_measurement_id INTEGER "
                    "REFERENCES measurements(id)"
                ))
            db.session.commit()
        db.create_all()
        inspector = inspect(db.engine)
        if "style_requests" in inspector.get_table_names():
            style_columns = {column["name"] for column in inspector.get_columns("style_requests")}
            style_migrations = {
                "request_no": "VARCHAR(30)",
                "request_type": "VARCHAR(20) NOT NULL DEFAULT 'NEW'",
                "existing_order_id": "INTEGER REFERENCES orders(id)",
                "garment_type_id": "INTEGER REFERENCES garment_types(id)",
                "measurement_id": "INTEGER REFERENCES measurements(id)",
                "reference_image_path": "VARCHAR(255)",
                "fabric_type": "VARCHAR(60)",
                "fabric_color": "VARCHAR(40)",
                "fabric_quantity": "VARCHAR(40)",
                "fabric_notes": "VARCHAR(255)",
                "request_state": "VARCHAR(30) NOT NULL DEFAULT 'SUBMITTED'",
                "assigned_employee_id": "INTEGER REFERENCES employees(id)",
                "assigned_by": "INTEGER REFERENCES users(id)",
                "assigned_at": "DATETIME",
                "reviewed_by": "INTEGER REFERENCES users(id)",
                "reviewed_at": "DATETIME",
                "review_note": "TEXT",
            }
            for name, definition in style_migrations.items():
                if name not in style_columns:
                    db.session.execute(text("ALTER TABLE style_requests ADD COLUMN %s %s" % (name, definition)))
            db.session.commit()

    @login_manager.user_loader
    def load_user(user_id):
        user = db.session.get(models.User, int(user_id))
        return user if user and user.is_active else None

    # Blueprints = groups of routes
    from app.routes import auth, admin, employee, customer, customers, orders, measurements, audit

    for module in (auth, admin, employee, customer, customers, orders, measurements, audit):
        app.register_blueprint(module.bp)

    # Helpers available in every template
    app.jinja_env.globals["csrf_input"] = lambda: Markup(
        '<input type="hidden" name="csrf_token" value="%s">' % generate_csrf()
    )

    @app.context_processor
    def inject_globals():
        unread = 0
        if current_user.is_authenticated:
            unread = models.Notification.query.filter_by(
                user_id=current_user.id, is_read=False, is_deleted=False
            ).count()
        return {"unread_count": unread}

    @app.template_filter("dt")
    def fmt_datetime(value):
        return value.strftime("%d %b %Y, %H:%M") if value else "-"

    @app.template_filter("d")
    def fmt_date(value):
        return value.strftime("%d %b %Y") if value else "-"

    @app.errorhandler(403)
    def forbidden(_e):
        return render_template("error.html", code=403, message="You do not have permission to view this page."), 403

    @app.errorhandler(404)
    def not_found(_e):
        return render_template("error.html", code=404, message="The page you asked for was not found."), 404

    @app.errorhandler(413)
    def too_large(_e):
        return render_template("error.html", code=413, message="Upload too large (max 16 MB per submit)."), 413

    return app
