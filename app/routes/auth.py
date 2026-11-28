"""Login, logout, home redirect and notifications (shared by all roles)."""
import re
from urllib.parse import urlparse

from flask import Blueprint, abort, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy import func, or_

from app import db
from app.models import (Customer, CustomerCategory, Designation, Employee, LoginLog, Notification, Role, User)
from app.utils.audit import log_action
from app.utils.helpers import get_role, next_code, paginate
from app.utils.notify import notify_admins

bp = Blueprint("auth", __name__)

HOME = {"admin": "admin.dashboard", "employee": "employee.dashboard", "customer": "customer.dashboard"}
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def initial_admin_setup_available():
    admin_role = Role.query.filter_by(name="admin").one_or_none()
    return bool(admin_role and not User.query.filter_by(
        role_id=admin_role.id, is_deleted=False
    ).first())


@bp.route("/")
def index():
    if current_user.is_authenticated:
        return redirect(url_for(HOME[current_user.role_name]))
    categories = CustomerCategory.query.order_by(CustomerCategory.name).all()
    registration_form = session.pop("registration_form", {})
    return render_template(
        "public/home.html",
        categories=categories,
        registration_form=registration_form,
        can_create_admin=initial_admin_setup_available(),
    )


@bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("auth.index"))
    if request.method == "GET":
        return redirect(url_for(
            "auth.index", login="1", next=request.args.get("next", "")
        ))

    nxt = request.form.get("next", request.args.get("next", ""))
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        user = User.query.filter(or_(
            User.username == username,
            func.lower(User.email) == username.lower(),
        )).first()
        ok = bool(user and user.is_active and user.check_password(password))
        db.session.add(LoginLog(user_id=user.id if user else None, username=username[:50],
                                success=ok, ip_address=request.remote_addr))
        db.session.commit()
        if ok:
            login_user(user, remember=bool(request.form.get("remember")))
            other_dashboards = {
                urlparse(url_for(endpoint)).path for role, endpoint in HOME.items() if role != user.role_name
            }
            if (nxt and not urlparse(nxt).netloc and nxt.startswith("/") and
                    urlparse(nxt).path not in other_dashboards):
                return redirect(nxt)
            return redirect(url_for("auth.index"))
        flash("Invalid username or password, or the account is deactivated.", "danger")
    return redirect(url_for("auth.index", login="1", next=nxt))


@bp.route("/register", methods=["GET", "POST"])
def register():
    if current_user.is_authenticated:
        return redirect(url_for("auth.index"))
    if request.method == "GET":
        return redirect(url_for("auth.index", register="1"))

    categories = CustomerCategory.query.order_by(CustomerCategory.name).all()
    f = request.form
    account_type = f.get("account_type", "customer")
    name = f.get("full_name", "").strip()
    email = f.get("email", "").strip().lower()
    username = f.get("username", "").strip()
    phone = f.get("phone", "").strip()
    password = f.get("password", "")
    form_values = {
        "account_type": account_type,
        "full_name": name,
        "email": email,
        "username": username,
        "phone": phone,
        "category_id": f.get("category_id", ""),
        "address": f.get("address", "").strip(),
    }
    errors = []
    if account_type not in {"customer", "employee", "admin"}:
        abort(400)
    if account_type == "admin" and not initial_admin_setup_available():
        flash("The initial admin account has already been created.", "warning")
        return redirect(url_for("auth.index", register="1"))
    if len(name) < 3:
        errors.append("Full name must have at least 3 characters.")
    if not EMAIL_RE.fullmatch(email):
        errors.append("Enter a valid email address.")
    if len(username) < 3:
        errors.append("Username must have at least 3 characters.")
    if account_type != "admin" and (
        not phone.replace("+", "").replace("-", "").isdigit() or not 7 <= len(phone) <= 15
    ):
        errors.append("Enter a valid phone number (7-15 digits).")
    if len(password) < 8:
        errors.append("Password must have at least 8 characters.")
    if password != f.get("confirm_password", ""):
        errors.append("The passwords do not match.")
    if User.query.filter_by(username=username).first():
        errors.append("That username is already taken.")
    if User.query.filter(func.lower(User.email) == email).first():
        errors.append("An account already uses that email address.")
    if account_type == "customer":
        category_id = request.form.get("category_id", type=int)
        category = db.session.get(CustomerCategory, category_id) if category_id else None
        if not category:
            errors.append("Select your customer category.")
        if Customer.query.filter_by(phone=phone).first():
            errors.append("An account already uses that phone number.")
    elif account_type == "employee":
        category = None
        if Employee.query.filter_by(phone=phone).first():
            errors.append("An employee account already uses that phone number.")
    else:
        category = None
    if errors:
        for error in errors:
            flash(error, "danger")
        session["registration_form"] = form_values
        return redirect(url_for("auth.index", register="1"))

    designation = None
    if account_type == "employee":
        designation = Designation.query.order_by(Designation.id).first()
        if not designation:
            flash("Employee registration is temporarily unavailable. Please contact the shop.", "danger")
            session["registration_form"] = form_values
            return redirect(url_for("auth.index", register="1"))

    user = User(username=username, email=email, full_name=name,
                role_id=get_role(account_type).id, is_enabled=(account_type != "employee"))
    user.set_password(password)
    db.session.add(user)
    db.session.flush()
    if account_type == "admin":
        log_action("CREATE", "InitialAdmin", user.id, new={"username": username})
        db.session.commit()
        flash("Your shop administrator account is ready. Please sign in to continue.", "success")
        return redirect(url_for("auth.index", login="1"))
    if account_type == "customer":
        customer = Customer(user_id=user.id, customer_code=next_code("CUS", Customer, "id"),
                            phone=phone, address=form_values["address"],
                            category_id=category.id)
        db.session.add(customer)
        db.session.flush()
        log_action("CREATE", "Customer", customer.id,
                   new={"customer_code": customer.customer_code, "full_name": name})
        db.session.commit()
        flash("Your customer account is ready. You can now sign in.", "success")
    else:
        employee = Employee(user_id=user.id, employee_code=next_code("EMP", Employee, "id"),
                            phone=phone, address="", designation_id=designation.id)
        db.session.add(employee)
        db.session.flush()
        log_action("CREATE", "EmployeeRegistration", employee.id,
                   new={"employee_code": employee.employee_code, "approval": "pending"})
        notify_admins("Employee registration pending",
                      "%s has registered and is awaiting admin approval." % name,
                      url_for("admin.employee_detail", employee_id=employee.id))
        db.session.commit()
        flash("Registration submitted. An administrator must approve your employee account before you can sign in.",
              "info")
    return redirect(url_for("auth.index"))


@bp.route("/logout", methods=["POST"])
@login_required
def logout():
    logout_user()
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("auth.index"))


@bp.route("/notifications")
@login_required
def notifications():
    query = Notification.query.filter_by(user_id=current_user.id, is_deleted=False).order_by(
        Notification.id.desc())
    return render_template("partials/notifications.html", pager=paginate(query))


@bp.route("/notifications/read", methods=["POST"])
@login_required
def mark_read():
    Notification.query.filter_by(user_id=current_user.id, is_read=False,
                                 is_deleted=False).update({"is_read": True})
    db.session.commit()
    return redirect(url_for("auth.notifications"))


@bp.route("/notifications/<int:notification_id>/open")
@login_required
def open_notification(notification_id):
    note = Notification.query.filter_by(
        id=notification_id, user_id=current_user.id, is_deleted=False
    ).first_or_404()
    if not note.is_read:
        note.is_read = True
        db.session.commit()
    target = urlparse(note.link or "")
    if note.link and not target.netloc and note.link.startswith("/") and not note.link.startswith("//"):
        return redirect(note.link)
    return redirect(url_for("auth.notifications"))
