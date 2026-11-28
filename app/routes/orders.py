"""Orders: create, assign, status workflow, fabrics. Used by admin + employee."""
from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import or_


from app import db
from app.models import (Customer, Employee, Fabric, FabricImage, GarmentType, GarmentReferenceImage,
                        StitchingProofImage, Order, OrderAssignment,
                        OrderChangeRequest, OrderItem, OrderStatus, OrderStatusHistory, ReferenceSuit, Style, User,
                        utcnow)
from app.utils.audit import changed, log_action, snapshot
from app.utils.decorators import role_required
from app.utils.helpers import get_status, paginate, parse_date
from app.utils.notify import notify
from app.utils.uploads import UploadError, save_image, save_many
from datetime import date

bp = Blueprint("orders", __name__, url_prefix="/orders")

STATUS_MESSAGES = {
    "Assigned": "Your order %s has been assigned to a tailor.",
    "In Progress": "Stitching has started for your order %s.",
    "Quality Check": "Your order %s is in quality check.",
    "Ready for Pickup": "Good news! Your order %s is READY FOR PICKUP.",
    "Delivered": "Your order %s has been delivered. Thank you!",
    "On Hold": "Your order %s is on hold. Please contact your tailor.",
    "Pending": "Your order %s is pending.",
}

STATUS_TRANSITIONS = {
    "Pending": {"Assigned", "On Hold"},
    "Assigned": {"In Progress", "On Hold"},
    "In Progress": {"Quality Check", "On Hold"},
    "Quality Check": {"In Progress", "Ready for Pickup", "On Hold"},
    "Ready for Pickup": {"Delivered", "On Hold"},
    "Delivered": set(),
}


def staff_orders():
    """Orders the logged-in staff member may see (employees: only theirs)."""
    query = Order.query.filter_by(is_deleted=False)
    if current_user.role_name == "employee":
        query = query.filter(Order.assigned_employee_id == current_user.employee.id)
    return query


def allowed_next_statuses(order):
    current = order.order_status
    if current.name == "On Hold":
        latest = (OrderStatusHistory.query.filter_by(order_id=order.id)
                  .order_by(OrderStatusHistory.id.desc()).first())
        if latest and latest.new_status_id == current.id and latest.old_status_id:
            previous = db.session.get(OrderStatus, latest.old_status_id)
            return [previous] if previous and previous.name != "Delivered" else []
        return []
    allowed = STATUS_TRANSITIONS.get(current.name, set())
    return OrderStatus.query.filter(OrderStatus.name.in_(allowed)).order_by(OrderStatus.sort_order).all()


def load_order(order_id):
    order = db.session.get(Order, order_id)
    if not order or order.is_deleted:
        abort(404)
    if current_user.role_name == "employee" and order.assigned_employee_id != current_user.employee.id:
        abort(403)
    return order


def can_update_status(order):
    return current_user.role_name == "admin" or (
        current_user.role_name == "employee" and order.assigned_employee_id == current_user.employee.id)


def set_status(order, status, note=""):
    """Change status, write history + audit + customer notification."""
    old = order.order_status
    order.status_id = status.id
    db.session.add(OrderStatusHistory(order_id=order.id, old_status_id=old.id if old else None,
                                      new_status_id=status.id, changed_by=current_user.id, note=note))
    log_action("STATUS_CHANGE", "Order", order.id, old={"status": old.name if old else "-"},
               new={"status": status.name, "note": note})
    notify(order.customer.user_id, "Order %s: %s" % (order.order_no, status.name),
           STATUS_MESSAGES.get(status.name, "Status changed to " + status.name) % order.order_no,
           url_for("customer.order_detail", order_id=order.id))


@bp.route("/")
@role_required("admin", "employee")
def list_orders():
    q = request.args.get("q", "").strip()
    status = request.args.get("status", "")
    query = (staff_orders().join(Customer, Order.customer_id == Customer.id)
             .join(User, Customer.user_id == User.id).join(OrderStatus, Order.status_id == OrderStatus.id))
    if q:
        like = "%" + q + "%"
        query = query.filter(or_(Order.order_no.ilike(like), User.full_name.ilike(like), Customer.phone.ilike(like)))
    if status:
        query = query.filter(OrderStatus.name == status)
    statuses = OrderStatus.query.order_by(OrderStatus.sort_order).all()
    return render_template("staff/order_list.html", pager=paginate(query.order_by(Order.id.desc())),
                           q=q, status=status, statuses=statuses)


@bp.route("/new", methods=["GET", "POST"])
@role_required("admin", "employee")
def new_order():
    customer_id = request.values.get("customer_id", type=int)
    if not customer_id:      # step 1: pick the customer
        from app.routes.customers import customer_query
        search = request.args.get("q", "").strip()
        return render_template("staff/order_pick_customer.html", pager=paginate(customer_query(search)), q=search)
    customer = db.session.get(Customer, customer_id)
    if not customer or customer.is_deleted:
        abort(404)

    ctx = dict(customer=customer,
               garments=GarmentType.query.order_by(GarmentType.name).all(),
               styles=Style.query.filter_by(is_deleted=False).order_by(Style.name).all(),
               suits=[s for s in customer.reference_suits if not s.is_deleted],
               employees=Employee.query.join(User).filter(Employee.is_deleted.is_(False), User.is_enabled.is_(True)).all(),
               current_measurement=customer.current_measurement,
               form=request.form, today=date.today().isoformat())
    if request.method == "GET":
        return render_template("staff/order_form.html", **ctx)

    f = request.form
    errors = []
    delivery = parse_date(f.get("expected_delivery"))
    if not delivery or delivery < date.today():
        errors.append("Expected delivery must be today or a future date.")
    method = f.get("measurement_method")
    suit = None
    if method == "MEASUREMENTS":
        if not customer.current_measurement:
            errors.append("This customer has no saved measurements. Take measurements first.")
    elif method == "REFERENCE_SUIT":
        suit_id = f.get("reference_suit_id", type=int)
        suit = db.session.get(ReferenceSuit, suit_id) if suit_id else None
        if not suit or suit.customer_id != customer.id or suit.is_deleted:
            errors.append("Select one of this customer's reference suits.")
    else:
        errors.append("Choose how the garment will be measured.")

    if current_user.role_name == "employee":
        employee = current_user.employee
    else:
        employee_raw = f.get("employee_id", "").strip()
        employee_id = f.get("employee_id", type=int)
        employee = db.session.get(Employee, employee_id) if employee_id else None
        if employee_raw and not employee:
            errors.append("Select an active employee.")
        if employee and (employee.is_deleted or not employee.user.is_enabled):
            errors.append("Select an active employee.")

    items = []
    for idx in f.getlist("idx"):
        garment_id = f.get("garment_" + idx, type=int)
        garment = db.session.get(GarmentType, garment_id) if garment_id else None
        try:
            qty = int(f.get("qty_" + idx) or 1)
        except ValueError:
            qty = 0
        if not garment or not 1 <= qty <= 50:
            errors.append("Each garment needs a type and a quantity from 1 to 50.")
            continue
        style_id = f.get("style_" + idx, type=int)
        if f.get("style_" + idx, "").strip() and style_id is None:
            errors.append("Select a valid design for each garment.")
            continue
        style = db.session.get(Style, style_id) if style_id else None
        if style_id and (not style or style.is_deleted):
            errors.append("Select a valid design for each garment.")
            continue
        reference_files = [x for x in request.files.getlist("reference_image_" + idx) if x and x.filename]
        if not reference_files:
            errors.append("Upload a garment/reference image for each garment.")
            continue
        items.append(dict(idx=idx, garment=garment, qty=qty, style_id=style_id))
    if not items:
        errors.append("Add at least one garment.")

    images = {i["idx"]: [x for x in request.files.getlist("images_" + i["idx"]) if x and x.filename] for i in items}
    if not errors:
        try:
            saved = {k: save_many(v, "fabrics") for k, v in images.items()}
            reference_saved = {i["idx"]: [save_image(v, "garments") for v in
                                           request.files.getlist("reference_image_" + i["idx"]) if v and v.filename]
                               for i in items}
        except UploadError as exc:
            errors.append(str(exc))
    if errors:
        for e in errors:
            flash(e, "danger")
        return render_template("staff/order_form.html", **ctx)

    status = get_status("Assigned" if employee else "Pending")
    order = Order(order_no="TMP-%s" % id(f), customer_id=customer.id, expected_delivery=delivery,
                  measurement_method=method, status_id=status.id,
                  special_instructions=f.get("special_instructions", "").strip(),
                  assigned_employee_id=employee.id if employee else None)
    db.session.add(order)
    db.session.flush()
    order.order_no = "TS-%d-%04d" % (date.today().year, order.id)     # unique, readable Order ID
    db.session.add(OrderStatusHistory(order_id=order.id, new_status_id=status.id,
                                      changed_by=current_user.id, note="Order created"))
    if employee:
        db.session.add(OrderAssignment(order_id=order.id, employee_id=employee.id, is_current=True))
    summary = []
    for it in items:
        idx = it["idx"]
        item = OrderItem(order_id=order.id, garment_type_id=it["garment"].id, quantity=it["qty"],
                         style_id=it["style_id"], special_instructions=f.get("item_note_" + idx, "").strip(),
                         measurement_id=customer.current_measurement.id if method == "MEASUREMENTS" else None,
                         reference_suit_id=suit.id if suit else None)
        db.session.add(item)
        db.session.flush()
        fabric = Fabric(order_item_id=item.id, fabric_type=f.get("fabric_type_" + idx, "").strip(),
                        color=f.get("color_" + idx, "").strip(), quantity_text=f.get("fabric_qty_" + idx, "").strip(),
                        notes=f.get("fabric_notes_" + idx, "").strip())
        db.session.add(fabric)
        db.session.flush()
        for path in saved[idx]:
            db.session.add(FabricImage(fabric_id=fabric.id, file_path=path))
        for path in reference_saved[idx]:
            db.session.add(GarmentReferenceImage(order_item_id=item.id, file_path=path))
        summary.append("%s x%d" % (it["garment"].name, it["qty"]))
    new = snapshot(order, only={"order_no", "customer_id", "expected_delivery", "measurement_method",
                                "assigned_employee_id", "special_instructions"})
    new["garments"] = ", ".join(summary)
    log_action("CREATE", "Order", order.id, new=new)
    notify(customer.user_id, "Order received", "We received your order %s." % order.order_no,
           url_for("customer.order_detail", order_id=order.id))
    if employee:
        notify(employee.user_id, "New order assigned", "Order %s for %s is assigned to you." % (
            order.order_no, customer.full_name), url_for("orders.detail", order_id=order.id))
    db.session.commit()
    flash("Order %s created." % order.order_no, "success")
    return redirect(url_for("orders.detail", order_id=order.id))


@bp.route("/<int:order_id>/proof-images", methods=["POST"])
@role_required("admin", "employee")
def add_proof_images(order_id):
    order = load_order(order_id)
    if current_user.role_name == "employee" and order.assigned_employee_id != current_user.employee.id:
        abort(403)
    try:
        paths = save_many(request.files.getlist("proof_images"), "proofs")
    except UploadError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("orders.detail", order_id=order.id))
    if not paths:
        flash("Choose at least one stitched garment image.", "warning")
    else:
        for path in paths:
            db.session.add(StitchingProofImage(order_id=order.id, uploader_id=current_user.id, file_path=path))
        log_action("UPLOAD", "StitchingProofImage", order.id,
                   new={"order": order.order_no, "proof_images": len(paths)})
        db.session.commit()
        notify(order.customer.user_id, "Stitched garment proof uploaded",
               "A new stitched garment photo was uploaded for order %s." % order.order_no,
               url_for("customer.order_detail", order_id=order.id))
        flash("Stitched garment photo(s) uploaded.", "success")
    return redirect(url_for("orders.detail", order_id=order.id))


@bp.route("/change-requests")
@role_required("admin", "employee")
def change_requests():
    state = request.args.get("state", "ALL")
    query = OrderChangeRequest.query.filter_by(is_deleted=False)
    if state != "ALL":
        query = query.filter_by(request_state=state)
    if current_user.role_name == "employee":
        query = query.filter(or_(OrderChangeRequest.assigned_to == current_user.id,
                                 OrderChangeRequest.assigned_to.is_(None)))
    return render_template("staff/order_change_requests.html",
                           pager=paginate(query.order_by(OrderChangeRequest.id.desc())), state=state)


@bp.route("/change-requests/<int:request_id>", methods=["GET", "POST"])
@role_required("admin", "employee")
def review_change_request(request_id):
    change_request = db.session.get(OrderChangeRequest, request_id)
    if not change_request or change_request.is_deleted:
        abort(404)
    if current_user.role_name == "employee" and change_request.assigned_to not in (None, current_user.id):
        abort(403)
    order = change_request.order
    pending = change_request.request_state == "PENDING_REVIEW"
    if request.method == "POST":
        if not pending:
            flash("This change request was already reviewed.", "warning")
            return redirect(url_for("orders.review_change_request", request_id=request_id))
        action = request.form.get("action")
        note = request.form.get("review_note", "").strip()
        old_state = change_request.request_state
        if action == "reject":
            if not note:
                flash("Provide a reason when rejecting a change request.", "danger")
                return redirect(url_for("orders.review_change_request", request_id=request_id))
            change_request.request_state = "REJECTED"
            message = "Your change request for order %s was rejected: %s" % (order.order_no, note[:150])
        elif action == "approve":
            if order.order_status.name == "Delivered":
                flash("Delivered orders cannot receive normal change approvals.", "danger")
                return redirect(url_for("orders.review_change_request", request_id=request_id))
            old_values, requested_values = change_request.previous, change_request.requested
            item = None
            garment = None
            style = None
            if "item_id" in old_values:
                item_id = old_values["item_id"]
                item = next((row for row in order.items if row.id == item_id), None)
                if not item:
                    flash("The requested order item no longer exists.", "danger")
                    return redirect(url_for("orders.review_change_request", request_id=request_id))
                if "garment_type" in old_values and item.garment_type.name != old_values["garment_type"]:
                    flash("The garment has changed since this request was submitted. Review the current order first.",
                          "danger")
                    return redirect(url_for("orders.review_change_request", request_id=request_id))
                if "style" in old_values and (item.style.name if item.style else "") != old_values["style"]:
                    flash("The style has changed since this request was submitted. Review the current order first.",
                          "danger")
                    return redirect(url_for("orders.review_change_request", request_id=request_id))
                fabric = item.fabrics[0] if item.fabrics else None
                if "fabric_type" in old_values and (fabric.fabric_type if fabric and fabric.fabric_type else "") != old_values["fabric_type"]:
                    flash("The fabric type has changed since this request was submitted.", "danger")
                    return redirect(url_for("orders.review_change_request", request_id=request_id))
                if "color" in old_values and (fabric.color if fabric and fabric.color else "") != old_values["color"]:
                    flash("The fabric color has changed since this request was submitted.", "danger")
                    return redirect(url_for("orders.review_change_request", request_id=request_id))
                if "fabric_quantity" in old_values and (fabric.quantity_text if fabric and fabric.quantity_text else "") != old_values["fabric_quantity"]:
                    flash("The fabric quantity has changed since this request was submitted.", "danger")
                    return redirect(url_for("orders.review_change_request", request_id=request_id))
                if "fabric_notes" in old_values and (fabric.notes if fabric and fabric.notes else "") != old_values["fabric_notes"]:
                    flash("The fabric notes have changed since this request was submitted.", "danger")
                    return redirect(url_for("orders.review_change_request", request_id=request_id))
                if "garment_type_id" in requested_values:
                    garment = db.session.get(GarmentType, requested_values["garment_type_id"])
                    if not garment:
                        flash("The requested garment type is no longer available.", "danger")
                        return redirect(url_for("orders.review_change_request", request_id=request_id))
                if "style_id" in requested_values:
                    style_id = requested_values["style_id"]
                    style = db.session.get(Style, style_id) if style_id else None
                    if style_id and (not style or style.is_deleted):
                        flash("The requested style is no longer available.", "danger")
                        return redirect(url_for("orders.review_change_request", request_id=request_id))
            if "special_instructions" in old_values:
                if (order.special_instructions or "") != old_values["special_instructions"]:
                    flash("The order instructions have changed since this request was submitted.", "danger")
                    return redirect(url_for("orders.review_change_request", request_id=request_id))
            if "special_instructions" in old_values:
                order.special_instructions = requested_values["special_instructions"]
            if item:
                if garment:
                    item.garment_type_id = garment.id
                if "style_id" in requested_values:
                    item.style_id = style.id if style else None
                if "reference_image" in requested_values:
                    db.session.add(GarmentReferenceImage(
                        order_item_id=item.id,
                        file_path=requested_values["reference_image"]))
                if any(key in requested_values for key in
                       ("fabric_type", "color", "fabric_quantity", "fabric_notes")):
                    fabric = item.fabrics[0] if item.fabrics else Fabric(order_item_id=item.id)
                    db.session.add(fabric)
                    if "fabric_type" in requested_values:
                        fabric.fabric_type = requested_values["fabric_type"]
                    if "color" in requested_values:
                        fabric.color = requested_values["color"]
                    if "fabric_quantity" in requested_values:
                        fabric.quantity_text = requested_values["fabric_quantity"]
                    if "fabric_notes" in requested_values:
                        fabric.notes = requested_values["fabric_notes"]
            change_request.request_state = "APPROVED"
            message = "Your approved change request for order %s has been applied." % order.order_no
            log_action("UPDATE", "Order", order.id, old=old_values, new=requested_values)
        else:
            abort(400)
        change_request.reviewed_by = current_user.id
        change_request.reviewed_at = utcnow()
        change_request.review_note = note
        if change_request.assigned_to is None:
            change_request.assigned_to = current_user.id
        log_action("STATUS_CHANGE", "OrderChangeRequest", change_request.id,
                   old={"request_state": old_state},
                   new={"request_state": change_request.request_state, "review_note": note})
        notify(change_request.customer.user_id, "Order change request " + change_request.request_state.lower(),
               message, url_for("customer.order_detail", order_id=order.id))
        db.session.commit()
        flash("Change request %s." % change_request.request_state.lower(), "success")
        return redirect(url_for("orders.change_requests"))
    return render_template("staff/order_change_review.html", change=change_request, order=order, pending=pending)


@bp.route("/<int:order_id>")
@role_required("admin", "employee")
def detail(order_id):
    order = load_order(order_id)
    employees = Employee.query.join(User).filter(Employee.is_deleted.is_(False), User.is_enabled.is_(True)).all()
    statuses = allowed_next_statuses(order)
    return render_template("staff/order_detail.html", order=order, employees=employees, statuses=statuses,
                           can_update=can_update_status(order))


@bp.route("/<int:order_id>/status", methods=["POST"])
@role_required("admin", "employee")
def change_status(order_id):
    order = load_order(order_id)
    if not can_update_status(order):
        abort(403)
    status_id = request.form.get("status_id", type=int)
    status = db.session.get(OrderStatus, status_id) if status_id else None
    if not status:
        flash("Select a status.", "danger")
    elif status.id == order.status_id:
        flash("The order already has this status.", "warning")
    elif status not in allowed_next_statuses(order):
        flash("Cannot change status from %s to %s." % (order.order_status.name, status.name), "danger")
    else:
        set_status(order, status, request.form.get("note", "").strip()[:250])
        db.session.commit()
        flash("Status updated to %s. The customer was notified." % status.name, "success")
    return redirect(url_for("orders.detail", order_id=order.id))


@bp.route("/<int:order_id>/assign", methods=["POST"])
@role_required("admin")
def assign(order_id):
    order = load_order(order_id)
    employee_id = request.form.get("employee_id", type=int)
    employee = db.session.get(Employee, employee_id) if employee_id else None
    if not employee or employee.is_deleted or not employee.user.is_enabled:
        flash("Select an active employee.", "danger")
        return redirect(url_for("orders.detail", order_id=order.id))
    if employee.id == order.assigned_employee_id:
        flash("The order is already assigned to this employee.", "warning")
        return redirect(url_for("orders.detail", order_id=order.id))
    old_name = order.assigned_employee.full_name if order.assigned_employee else "-"
    OrderAssignment.query.filter_by(order_id=order.id, is_current=True).update({"is_current": False})
    db.session.add(OrderAssignment(order_id=order.id, employee_id=employee.id, is_current=True))
    order.assigned_employee_id = employee.id
    log_action("UPDATE", "Order", order.id, old={"assigned_employee": old_name},
               new={"assigned_employee": employee.full_name})
    if order.order_status.name == "Pending":
        set_status(order, get_status("Assigned"), "Assigned to " + employee.full_name)
    notify(employee.user_id, "New order assigned", "Order %s is assigned to you." % order.order_no,
           url_for("orders.detail", order_id=order.id))
    db.session.commit()
    flash("Order assigned to %s." % employee.full_name, "success")
    return redirect(url_for("orders.detail", order_id=order.id))


@bp.route("/<int:order_id>/edit", methods=["GET", "POST"])
@role_required("admin")
def edit(order_id):
    order = load_order(order_id)
    if request.method == "POST":
        delivery = parse_date(request.form.get("expected_delivery"))
        if not delivery:
            flash("Enter a valid delivery date.", "danger")
        else:
            old = {"expected_delivery": order.expected_delivery.isoformat(),
                   "special_instructions": order.special_instructions or ""}
            order.expected_delivery = delivery
            order.special_instructions = request.form.get("special_instructions", "").strip()
            new = {"expected_delivery": delivery.isoformat(), "special_instructions": order.special_instructions}
            o, n = changed(old, new)
            if n:
                log_action("UPDATE", "Order", order.id, old=o, new=n)
            db.session.commit()
            flash("Order updated.", "success")
            return redirect(url_for("orders.detail", order_id=order.id))
    return render_template("staff/order_edit.html", order=order)


@bp.route("/<int:order_id>/delete", methods=["POST"])
@role_required("admin")
def delete(order_id):
    order = load_order(order_id)
    old = snapshot(order, only={"order_no", "customer_id", "status_id", "expected_delivery"})
    order.soft_delete()
    log_action("DELETE", "Order", order.id, old=old)
    db.session.commit()
    flash("Order %s deleted (kept in audit history)." % order.order_no, "warning")
    return redirect(url_for("orders.list_orders"))


@bp.route("/<int:order_id>/fabrics/<int:fabric_id>/images", methods=["POST"])
@role_required("admin", "employee")
def add_fabric_images(order_id, fabric_id):
    order = load_order(order_id)
    fabric = db.session.get(Fabric, fabric_id)
    if not fabric or fabric.item.order_id != order.id:
        abort(404)
    try:
        paths = save_many(request.files.getlist("images"), "fabrics")
    except UploadError as exc:
        flash(str(exc), "danger")
        return redirect(url_for("orders.detail", order_id=order.id))
    if not paths:
        flash("Choose at least one image.", "warning")
    else:
        for p in paths:
            db.session.add(FabricImage(fabric_id=fabric.id, file_path=p))
        log_action("UPDATE", "Fabric", fabric.id, new={"images_added": len(paths), "order": order.order_no})
        db.session.commit()
        flash("%d picture(s) added." % len(paths), "success")
    return redirect(url_for("orders.detail", order_id=order.id))
