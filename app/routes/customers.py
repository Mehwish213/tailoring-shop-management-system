"""Customer management for staff (admin + employee)."""
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import or_

from app import db
from app.models import AuditLog, Customer, CustomerCategory, User
from app.utils.audit import changed, log_action, snapshot
from app.utils.decorators import role_required
from app.utils.helpers import get_role, next_code, paginate

bp = Blueprint("customers", __name__, url_prefix="/customers")


def customer_query(search=""):
    query = Customer.query.join(User, Customer.user_id == User.id).filter(Customer.is_deleted.is_(False))
    if search:
        like = "%" + search + "%"
        query = query.filter(or_(User.full_name.ilike(like), Customer.phone.ilike(like),
                                 Customer.customer_code.ilike(like)))
    return query.order_by(Customer.id.desc())


@bp.route("/")
@role_required("admin", "employee")
def list_customers():
    search = request.args.get("q", "").strip()
    return render_template("staff/customers.html", pager=paginate(customer_query(search)), q=search)


@bp.route("/new", methods=["GET", "POST"])
@role_required("admin", "employee")
def new_customer():
    categories = CustomerCategory.query.order_by(CustomerCategory.id).all()
    if request.method == "POST":
        f = request.form
        name, phone = f.get("full_name", "").strip(), f.get("phone", "").strip()
        address = f.get("address", "").strip()
        username = f.get("username", "").strip() or phone
        password = f.get("password", "") or phone
        category_id = f.get("category_id", type=int)
        category = db.session.get(CustomerCategory, category_id) if category_id else None
        errors = []
        if len(name) < 3:
            errors.append("Full name must have at least 3 characters.")
        if not phone.replace("+", "").replace("-", "").isdigit() or not 7 <= len(phone) <= 15:
            errors.append("Enter a valid phone number (7-15 digits).")
        if not category:
            errors.append("Select a customer category.")
        if len(password) < 4:
            errors.append("Password must have at least 4 characters.")
        if Customer.query.filter_by(phone=phone).first():
            errors.append("A customer with this phone number already exists.")
        if User.query.filter_by(username=username).first():
            errors.append("That username is already taken.")
        if errors:
            for e in errors:
                flash(e, "danger")
            return render_template("staff/customer_form.html", categories=categories, form=f, customer=None)

        user = User(username=username, full_name=name, role_id=get_role("customer").id)
        user.set_password(password)
        db.session.add(user)
        db.session.flush()
        customer = Customer(user_id=user.id, phone=phone, address=address, category_id=category.id,
                            customer_code=next_code("CUS", Customer, "id"))
        db.session.add(customer)
        db.session.flush()
        log_action("CREATE", "Customer", customer.id, new={**snapshot(customer), "full_name": name})
        db.session.commit()
        flash("Customer %s registered. Login: %s" % (customer.customer_code, username), "success")
        return redirect(url_for("customers.detail", customer_id=customer.id))
    return render_template("staff/customer_form.html", categories=categories, form={}, customer=None)


def load(customer_id):
    customer = db.session.get(Customer, customer_id)
    if not customer or customer.is_deleted:
        abort(404)
    return customer


@bp.route("/<int:customer_id>")
@role_required("admin", "employee")
def detail(customer_id):
    customer = load(customer_id)
    versions = sorted(customer.measurements, key=lambda m: m.version_no, reverse=True)
    orders = sorted([o for o in customer.orders if not o.is_deleted], key=lambda o: o.id, reverse=True)
    suits = [s for s in customer.reference_suits if not s.is_deleted]
    logs = []
    if current_user.role_name == "admin":
        logs = (AuditLog.query.filter_by(entity_type="Customer", record_id=customer.id)
                .order_by(AuditLog.id.desc()).limit(15).all())
    return render_template("staff/customer_detail.html", customer=customer, versions=versions,
                           orders=orders, suits=suits, logs=logs)


@bp.route("/<int:customer_id>/edit", methods=["GET", "POST"])
@role_required("admin")
def edit(customer_id):
    abort(403)
    customer = load(customer_id)
    if request.method == "POST":
        f = request.form
        name, phone = f.get("full_name", "").strip(), f.get("phone", "").strip()
        errors = []
        if len(name) < 3:
            errors.append("Full name must have at least 3 characters.")
        if not phone.replace("+", "").replace("-", "").isdigit() or not 7 <= len(phone) <= 15:
            errors.append("Enter a valid phone number.")
        clash = Customer.query.filter(Customer.phone == phone, Customer.id != customer.id).first()
        if clash:
            errors.append("Another customer already uses this phone number.")
        if errors:
            for e in errors:
                flash(e, "danger")
            return render_template("staff/customer_form.html", categories=[], form=f, customer=customer)
        old = {"full_name": customer.full_name, "phone": customer.phone, "address": customer.address}
        customer.user.full_name = name
        customer.phone = phone
        customer.address = f.get("address", "").strip()
        new = {"full_name": name, "phone": phone, "address": customer.address}
        if f.get("password"):
            customer.user.set_password(f["password"])
            new["password"] = "(reset by admin)"
            old["password"] = "-"
        o, n = changed(old, new)
        if n:
            log_action("UPDATE", "Customer", customer.id, old=o, new=n)
        db.session.commit()
        flash("Customer updated.", "success")
        return redirect(url_for("customers.detail", customer_id=customer.id))
    form = {"full_name": customer.full_name, "phone": customer.phone, "address": customer.address}
    return render_template("staff/customer_form.html", categories=[], form=form, customer=customer)


@bp.route("/<int:customer_id>/delete", methods=["POST"])
@role_required("admin")
def delete(customer_id):
    customer = load(customer_id)
    old = snapshot(customer)
    customer.soft_delete()
    customer.user.is_enabled = False
    customer.user.soft_delete()
    log_action("DELETE", "Customer", customer.id, old=old)
    db.session.commit()
    flash("Customer deleted (record kept in audit history).", "warning")
    return redirect(url_for("customers.list_customers"))
