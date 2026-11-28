"""Admin portal: dashboard, employees, style gallery management."""
from datetime import date, timedelta

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import func, or_

from app import db
from app.models import (AuditLog, Customer, Designation, Employee, Fabric, GarmentReferenceImage,
                        Order, OrderAssignment, OrderItem, OrderStatus, OrderStatusHistory, Style, StyleCategory,
                        StyleRequest, User, PENDING_GROUP, PROGRESS_GROUP, COMPLETED_GROUP, DELIVERED_GROUP, utcnow)
from app.utils.audit import changed, log_action, snapshot
from app.utils.decorators import role_required
from app.utils.helpers import count_group, get_role, get_status, next_code, paginate
from app.utils.notify import notify
from app.utils.uploads import UploadError, save_image

bp = Blueprint("admin", __name__, url_prefix="/admin")


@bp.route("/profile", methods=["GET", "POST"])
@role_required("admin")
def profile():
    if request.method == "POST":
        name = request.form.get("full_name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        errors = []
        if len(name) < 3:
            errors.append("Full name must have at least 3 characters.")
        if email and not email.count("@") == 1:
            errors.append("Enter a valid email address.")
        if password and len(password) < 8:
            errors.append("Password must be at least 8 characters.")
        if email:
            clash = User.query.filter(func.lower(User.email) == email, User.id != current_user.id).first()
            if clash:
                errors.append("Another account already uses this email address.")
        if errors:
            for error in errors:
                flash(error, "danger")
            return render_template("admin/profile.html",
                                   form={"full_name": name, "email": email})
        old = {"full_name": current_user.full_name, "email": current_user.email or ""}
        current_user.full_name = name
        current_user.email = email or None
        if password:
            current_user.set_password(password)
        new = {"full_name": name, "email": email}
        o, n = changed(old, new)
        if n:
            log_action("UPDATE", "User", current_user.id, old=o, new=n)
        db.session.commit()
        flash("Profile updated.", "success")
        return redirect(url_for("admin.profile"))
    return render_template("admin/profile.html",
                           form={"full_name": current_user.full_name,
                                 "email": current_user.email or ""})


@bp.route("/dashboard")
@role_required("admin")
def dashboard():
    orders = Order.query.filter_by(is_deleted=False)
    stats = {
        "customers": Customer.query.filter_by(is_deleted=False).count(),
        "employees": Employee.query.filter_by(is_deleted=False).count(),
        "orders": orders.count(),
        "pending": count_group(orders, PENDING_GROUP),
        "progress": count_group(orders, PROGRESS_GROUP),
        "completed": count_group(orders, COMPLETED_GROUP),
        "delivered": count_group(orders, DELIVERED_GROUP),
    }
    overview = [(s, Order.query.filter_by(is_deleted=False, status_id=s.id).count())
                for s in OrderStatus.query.order_by(OrderStatus.sort_order).all()]
    # orders per month for the last 6 months
    monthly, today = [], date.today()
    for back in range(5, -1, -1):
        month, year = today.month - back, today.year
        while month < 1:
            month, year = month + 12, year - 1
        start = date(year, month, 1)
        end = date(year + (month == 12), month % 12 + 1, 1)
        count = Order.query.filter(Order.is_deleted.is_(False), Order.order_date >= start,
                                   Order.order_date < end).count()
        monthly.append((start.strftime("%b %Y"), count))
    activity = [(e, AuditLog.query.filter_by(user_id=e.user_id).count()) for e in
                Employee.query.filter_by(is_deleted=False).all()]
    return render_template("admin/dashboard.html", stats=stats, overview=overview, monthly=monthly,
                           max_month=max([m[1] for m in monthly] + [1]),
                           recent_orders=orders.order_by(Order.id.desc()).limit(6).all(),
                           recent_customers=Customer.query.filter_by(is_deleted=False).order_by(
                               Customer.id.desc()).limit(6).all(),
                           activity=activity, total_orders=max(stats["orders"], 1))


# ---------------------------------------------------------------- employees
def employee_form_data(f):
    return {"full_name": f.get("full_name", "").strip(), "phone": f.get("phone", "").strip(),
            "address": f.get("address", "").strip()}


def validate_employee(data, designation):
    errors = []
    if len(data["full_name"]) < 3:
        errors.append("Full name must have at least 3 characters.")
    if not data["phone"].replace("+", "").replace("-", "").isdigit() or not 7 <= len(data["phone"]) <= 15:
        errors.append("Enter a valid phone number.")
    if not designation:
        errors.append("Select a role / designation.")
    return errors


@bp.route("/employees")
@role_required("admin")
def employees():
    search = request.args.get("q", "").strip()
    query = Employee.query.join(User, Employee.user_id == User.id).filter(Employee.is_deleted.is_(False))
    if search:
        like = "%" + search + "%"
        query = query.filter(or_(User.full_name.ilike(like), Employee.phone.ilike(like),
                                 Employee.employee_code.ilike(like)))
    return render_template("admin/employees.html", pager=paginate(query.order_by(Employee.id.desc())), q=search)


@bp.route("/employees/new", methods=["GET", "POST"])
@role_required("admin")
def new_employee():
    designations = Designation.query.all()
    if request.method == "POST":
        f = request.form
        data = employee_form_data(f)
        username, password = f.get("username", "").strip(), f.get("password", "")
        designation_id = f.get("designation_id", type=int)
        designation = db.session.get(Designation, designation_id) if designation_id else None
        errors = validate_employee(data, designation)
        if len(username) < 3:
            errors.append("Username must have at least 3 characters.")
        if len(password) < 6:
            errors.append("Password must have at least 6 characters.")
        if User.query.filter_by(username=username).first():
            errors.append("That username is already taken.")
        if errors:
            for e in errors:
                flash(e, "danger")
            return render_template("admin/employee_form.html", designations=designations, form=f, employee=None)
        user = User(username=username, full_name=data["full_name"], role_id=get_role("employee").id)
        user.set_password(password)
        db.session.add(user)
        db.session.flush()
        emp = Employee(user_id=user.id, phone=data["phone"], address=data["address"],
                       designation_id=designation.id, employee_code=next_code("EMP", Employee, "id"))
        db.session.add(emp)
        db.session.flush()
        log_action("CREATE", "Employee", emp.id, new={**snapshot(emp), "full_name": data["full_name"]})
        db.session.commit()
        flash("Employee %s created." % emp.employee_code, "success")
        return redirect(url_for("admin.employee_detail", employee_id=emp.id))
    return render_template("admin/employee_form.html", designations=designations, form={}, employee=None)


def load_employee(employee_id):
    emp = db.session.get(Employee, employee_id)
    if not emp or emp.is_deleted:
        abort(404)
    return emp


@bp.route("/employees/<int:employee_id>")
@role_required("admin")
def employee_detail(employee_id):
    emp = load_employee(employee_id)
    mine = Order.query.filter_by(is_deleted=False, assigned_employee_id=emp.id)
    stats = {"total": mine.count(), "pending": count_group(mine, PENDING_GROUP),
             "progress": count_group(mine, PROGRESS_GROUP),
             "completed": count_group(mine, COMPLETED_GROUP) + count_group(mine, DELIVERED_GROUP)}
    actions = AuditLog.query.filter_by(user_id=emp.user_id).count()
    return render_template("admin/employee_detail.html", emp=emp, stats=stats, actions=actions,
                           orders=mine.order_by(Order.id.desc()).limit(20).all())


@bp.route("/employees/<int:employee_id>/edit", methods=["GET", "POST"])
@role_required("admin")
def edit_employee(employee_id):
    abort(403)
    emp = load_employee(employee_id)
    designations = Designation.query.all()
    if request.method == "POST":
        f = request.form
        data = employee_form_data(f)
        designation_id = f.get("designation_id", type=int)
        designation = db.session.get(Designation, designation_id) if designation_id else None
        errors = validate_employee(data, designation)
        if f.get("password") and len(f["password"]) < 6:
            errors.append("New password must have at least 6 characters.")
        if errors:
            for e in errors:
                flash(e, "danger")
            return render_template("admin/employee_form.html", designations=designations, form=f, employee=emp)
        old = {"full_name": emp.full_name, "phone": emp.phone, "address": emp.address,
               "designation": emp.designation.name}
        emp.user.full_name, emp.phone, emp.address = data["full_name"], data["phone"], data["address"]
        emp.designation_id = designation.id
        new = {"full_name": data["full_name"], "phone": data["phone"], "address": data["address"],
               "designation": designation.name}
        if f.get("password"):
            emp.user.set_password(f["password"])
            old["password"], new["password"] = "-", "(reset by admin)"
        o, n = changed(old, new)
        if n:
            log_action("UPDATE", "Employee", emp.id, old=o, new=n)
        db.session.commit()
        flash("Employee updated.", "success")
        return redirect(url_for("admin.employee_detail", employee_id=emp.id))
    form = {"full_name": emp.full_name, "phone": emp.phone, "address": emp.address,
            "designation_id": emp.designation_id}
    return render_template("admin/employee_form.html", designations=designations, form=form, employee=emp)


@bp.route("/employees/<int:employee_id>/toggle", methods=["POST"])
@role_required("admin")
def toggle_employee(employee_id):
    emp = load_employee(employee_id)
    emp.user.is_enabled = not emp.user.is_enabled
    emp.status = "active" if emp.user.is_enabled else "inactive"
    log_action("UPDATE", "Employee", emp.id, old={"account_status": "inactive" if emp.user.is_enabled else "active"},
               new={"account_status": emp.status})
    db.session.commit()
    flash("Employee %s." % ("activated" if emp.user.is_enabled else "deactivated"), "success")
    return redirect(url_for("admin.employee_detail", employee_id=emp.id))


# ---------------------------------------------------------------- style gallery
@bp.route("/styles")
@role_required("admin")
def styles():
    selected = request.args.get("category", type=int)
    query = Style.query.filter_by(is_deleted=False)
    if selected:
        query = query.filter_by(category_id=selected)
    return render_template("admin/styles.html", pager=paginate(query.order_by(Style.id.desc())),
                           categories=StyleCategory.query.all(), selected=selected)


def save_style(style=None):
    f = request.form
    name, description = f.get("name", "").strip(), f.get("description", "").strip()
    category_id = f.get("category_id", type=int)
    category = db.session.get(StyleCategory, category_id) if category_id else None
    errors = []
    if len(name) < 2:
        errors.append("Design name is required.")
    if not category:
        errors.append("Select a category.")
    image = request.files.get("image")
    path = None
    if image and image.filename:
        try:
            path = save_image(image, "styles")
        except UploadError as exc:
            errors.append(str(exc))
    return name, description, category, path, errors


@bp.route("/styles/new", methods=["GET", "POST"])
@role_required("admin")
def new_style():
    categories = StyleCategory.query.all()
    if request.method == "POST":
        name, description, category, path, errors = save_style()
        if errors:
            for e in errors:
                flash(e, "danger")
            return render_template("admin/style_form.html", categories=categories, form=request.form, style=None)
        style = Style(name=name, description=description, category_id=category.id, image_path=path,
                      code=next_code("STY", Style, "id"))
        db.session.add(style)
        db.session.flush()
        log_action("CREATE", "Style", style.id, new=snapshot(style))
        db.session.commit()
        flash("Design %s added." % style.code, "success")
        return redirect(url_for("admin.styles"))
    return render_template("admin/style_form.html", categories=categories, form={}, style=None)


@bp.route("/styles/<int:style_id>/edit", methods=["GET", "POST"])
@role_required("admin")
def edit_style(style_id):
    style = db.session.get(Style, style_id)
    if not style or style.is_deleted:
        abort(404)
    categories = StyleCategory.query.all()
    if request.method == "POST":
        name, description, category, path, errors = save_style(style)
        if errors:
            for e in errors:
                flash(e, "danger")
            return render_template("admin/style_form.html", categories=categories, form=request.form, style=style)
        old = snapshot(style)
        style.name, style.description, style.category_id = name, description, category.id
        if path:
            style.image_path = path
        o, n = changed(old, snapshot(style))
        if n:
            log_action("UPDATE", "Style", style.id, old=o, new=n)
        db.session.commit()
        flash("Design updated.", "success")
        return redirect(url_for("admin.styles"))
    form = {"name": style.name, "description": style.description, "category_id": style.category_id}
    return render_template("admin/style_form.html", categories=categories, form=form, style=style)


@bp.route("/styles/<int:style_id>/delete", methods=["POST"])
@role_required("admin")
def delete_style(style_id):
    style = db.session.get(Style, style_id)
    if not style or style.is_deleted:
        abort(404)
    old = snapshot(style)
    style.soft_delete()
    log_action("DELETE", "Style", style.id, old=old)
    db.session.commit()
    flash("Design removed from the gallery.", "warning")
    return redirect(url_for("admin.styles"))


@bp.route("/style-requests")
@role_required("admin")
def style_requests():
    state = request.args.get("state", "ALL")
    query = StyleRequest.query.filter_by(is_deleted=False)
    if state != "ALL":
        query = query.filter_by(request_state=state)
    states = ["ALL", "SUBMITTED", "UNDER_REVIEW", "APPROVED", "ASSIGNED", "IN_PROGRESS",
              "QUALITY_CHECK", "READY_FOR_PICKUP", "DELIVERED", "REJECTED"]
    return render_template("admin/style_requests.html",
                           pager=paginate(query.order_by(StyleRequest.id.desc())),
                           state=state, states=states)


@bp.route("/style-requests/<int:request_id>", methods=["GET", "POST"])
@role_required("admin")
def style_request_detail(request_id):
    style_request = db.session.get(StyleRequest, request_id)
    if not style_request or style_request.is_deleted:
        abort(404)
    employees = Employee.query.join(User).filter(Employee.is_deleted.is_(False),
                                                User.is_enabled.is_(True)).all()
    if request.method == "POST":
        action = request.form.get("action")
        note = request.form.get("review_note", "").strip()
        if action == "review":
            style_request.request_state = "UNDER_REVIEW"
        elif action == "reject":
            if not note:
                flash("A rejection reason is required.", "danger")
                return redirect(url_for("admin.style_request_detail", request_id=request_id))
            style_request.request_state = "REJECTED"
            style_request.review_note = note
            style_request.reviewed_by = current_user.id
            style_request.reviewed_at = utcnow()
            notify(style_request.customer.user_id, "Style request rejected",
                   "%s was rejected: %s" % (style_request.request_no, note[:150]),
                   url_for("customer.gallery"))
        elif action == "approve":
            style_request.request_state = "APPROVED"
            style_request.review_note = note or None
            style_request.reviewed_by = current_user.id
            style_request.reviewed_at = utcnow()
            notify(style_request.customer.user_id, "Style request approved",
                   "%s was approved and is ready for tailor assignment." % style_request.request_no,
                   url_for("customer.gallery"))
        elif action == "assign":
            employee_id = request.form.get("employee_id", type=int)
            employee = db.session.get(Employee, employee_id) if employee_id else None
            if not employee or employee.is_deleted or not employee.user.is_enabled:
                flash("Select an active, eligible tailor.", "danger")
                return redirect(url_for("admin.style_request_detail", request_id=request_id))
            if style_request.request_state not in ("APPROVED", "ASSIGNED"):
                flash("Approve the request before assigning a tailor.", "danger")
                return redirect(url_for("admin.style_request_detail", request_id=request_id))
            style_request.assigned_employee_id = employee.id
            style_request.assigned_by = current_user.id
            style_request.assigned_at = utcnow()
            style_request.request_state = "ASSIGNED"
            if style_request.request_type == "EXISTING" and style_request.existing_order:
                target_order = style_request.existing_order
                target_order.assigned_employee_id = employee.id
                db.session.add(OrderAssignment(order_id=target_order.id, employee_id=employee.id, is_current=True))
                if target_order.order_status.name == "Pending":
                    assigned_status = get_status("Assigned")
                    old_status_id = target_order.status_id
                    target_order.status_id = assigned_status.id
                    db.session.add(OrderStatusHistory(order_id=target_order.id,
                                                      old_status_id=old_status_id,
                                                      new_status_id=assigned_status.id,
                                                      changed_by=current_user.id,
                                                      note="Assigned for approved style request"))
                link = url_for("orders.detail", order_id=target_order.id)
            else:
                assigned_status = get_status("Assigned")
                target_order = Order(order_no="TMP-%d" % style_request.id,
                                     customer_id=style_request.customer_id,
                                     expected_delivery=date.today() + timedelta(days=30),
                                     measurement_method="MEASUREMENTS",
                                     status_id=assigned_status.id,
                                     assigned_employee_id=employee.id,
                                     special_instructions=style_request.note)
                db.session.add(target_order)
                db.session.flush()
                target_order.order_no = "TS-%d-%04d" % (date.today().year, target_order.id)
                db.session.add(OrderAssignment(order_id=target_order.id, employee_id=employee.id, is_current=True))
                db.session.add(OrderStatusHistory(order_id=target_order.id, new_status_id=assigned_status.id,
                                                  changed_by=current_user.id,
                                                  note="Created from approved style request"))
                item = OrderItem(order_id=target_order.id,
                                 garment_type_id=style_request.garment_type_id,
                                 quantity=1, style_id=style_request.style_id,
                                 measurement_id=style_request.measurement_id,
                                 special_instructions=style_request.note)
                db.session.add(item)
                db.session.flush()
                db.session.add(Fabric(order_item_id=item.id, fabric_type=style_request.fabric_type,
                                      color=style_request.fabric_color,
                                      quantity_text=style_request.fabric_quantity,
                                      notes=style_request.fabric_notes))
                if style_request.reference_image_path:
                    db.session.add(GarmentReferenceImage(order_item_id=item.id,
                                                         file_path=style_request.reference_image_path))
                style_request.existing_order_id = target_order.id
                link = url_for("orders.detail", order_id=target_order.id)
            notify(employee.user_id, "Style request assigned",
                   "%s has been assigned to you. Review the style, reference image and measurements." %
                   style_request.request_no,
                   link)
            notify(style_request.customer.user_id, "Style request assigned",
                   "%s was assigned to %s (%s)." % (
                       style_request.request_no, employee.full_name, employee.phone),
                   url_for("customer.order_detail", order_id=target_order.id))
        else:
            flash("Choose a valid review action.", "danger")
            return redirect(url_for("admin.style_request_detail", request_id=request_id))
        log_action("UPDATE", "StyleRequest", style_request.id,
                   new={"request_state": style_request.request_state,
                        "assigned_employee_id": style_request.assigned_employee_id,
                        "review_note": style_request.review_note})
        db.session.commit()
        flash("Style request updated.", "success")
        return redirect(url_for("admin.style_request_detail", request_id=request_id))
    return render_template("admin/style_request_detail.html", style_request=style_request,
                           employees=employees)
