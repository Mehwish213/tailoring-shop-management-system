"""Employee dashboard."""
from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import or_
from app import db
from app.utils.audit import changed, log_action

from app.models import (AuditLog, MeasurementRequest, Order, OrderChangeRequest, PENDING_GROUP, PROGRESS_GROUP,
                        COMPLETED_GROUP, DELIVERED_GROUP)
from app.utils.decorators import role_required
from app.utils.helpers import count_group

bp = Blueprint("employee", __name__, url_prefix="/employee")


@bp.route("/profile", methods=["GET", "POST"])
@role_required("employee")
def profile():
    employee = current_user.employee
    if request.method == "POST":
        name = request.form.get("full_name", "").strip()
        phone = request.form.get("phone", "").strip()
        address = request.form.get("address", "").strip()
        password = request.form.get("password", "")
        errors = []
        if len(name) < 3:
            errors.append("Full name must have at least 3 characters.")
        if not phone.replace("+", "").replace("-", "").isdigit() or not 7 <= len(phone) <= 15:
            errors.append("Enter a valid phone number.")
        if password and len(password) < 6:
            errors.append("Password must be at least 6 characters.")
        if errors:
            for error in errors:
                flash(error, "danger")
            return render_template("employee/profile.html", employee=employee,
                                   form={"full_name": name, "phone": phone, "address": address})
        old = {"full_name": employee.full_name, "phone": employee.phone, "address": employee.address or ""}
        employee.user.full_name = name
        employee.phone = phone
        employee.address = address
        if password:
            employee.user.set_password(password)
        new = {"full_name": name, "phone": phone, "address": address}
        o, n = changed(old, new)
        if n:
            log_action("UPDATE", "Employee", employee.id, old=o, new=n)
        db.session.commit()
        flash("Profile updated.", "success")
        return redirect(url_for("employee.profile"))
    form = {"full_name": employee.full_name, "phone": employee.phone, "address": employee.address or ""}
    return render_template("employee/profile.html", employee=employee, form=form)


@bp.route("/dashboard")
@role_required("employee")
def dashboard():
    mine = Order.query.filter_by(is_deleted=False, assigned_employee_id=current_user.employee.id)
    stats = {
        "total": mine.count(),
        "pending": count_group(mine, PENDING_GROUP),
        "progress": count_group(mine, PROGRESS_GROUP),
        "completed": count_group(mine, COMPLETED_GROUP),
        "delivered": count_group(mine, DELIVERED_GROUP),
    }
    recent_orders = mine.order_by(Order.id.desc()).limit(6).all()
    activities = AuditLog.query.filter_by(user_id=current_user.id).order_by(AuditLog.id.desc()).limit(8).all()
    pending_requests = MeasurementRequest.query.filter(
        MeasurementRequest.is_deleted.is_(False), MeasurementRequest.request_state == "PENDING_VERIFICATION",
        or_(MeasurementRequest.assigned_to == current_user.id, MeasurementRequest.assigned_to.is_(None))).count()
    pending_change_requests = OrderChangeRequest.query.filter(
        OrderChangeRequest.is_deleted.is_(False), OrderChangeRequest.request_state == "PENDING_REVIEW",
        or_(OrderChangeRequest.assigned_to == current_user.id,
            OrderChangeRequest.assigned_to.is_(None))).count()
    return render_template("employee/dashboard.html", stats=stats, recent_orders=recent_orders,
                           activities=activities, pending_requests=pending_requests,
                           pending_change_requests=pending_change_requests)
