"""Customer portal: everything here is limited to the logged-in customer's own data."""
import json
from datetime import date, timedelta
import re

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import func

from app import db
from app.models import (GarmentType, CustomerCategory, Measurement, MeasurementRequest, MeasurementRequestValue,
                        MeasurementTemplate, MeasurementUnit, Notification, Order, OrderChangeRequest, OrderStatus,
                        Style, StyleCategory, StyleRequest, OrderItem, Fabric, FabricImage,
                        GarmentReferenceImage, ReferenceSuit, OrderStatusHistory, utcnow)
from app.utils.audit import log_action
from app.utils.decorators import role_required
from app.utils.helpers import paginate, parse_measurements, get_status, parse_date
from app.utils.notify import notify, notify_admins
from app.utils.uploads import UploadError, save_image

bp = Blueprint("customer", __name__, url_prefix="/my")


def me():
    return current_user.customer


def my_orders():
    return Order.query.filter_by(customer_id=me().id, is_deleted=False)


@bp.route("/dashboard")
@role_required("customer")
def dashboard():
    orders = my_orders().order_by(Order.id.desc()).all()
    current = [o for o in orders if o.order_status.name != "Delivered"]
    previous = [o for o in orders if o.order_status.name == "Delivered"]
    notes = Notification.query.filter_by(user_id=current_user.id, is_deleted=False).order_by(
        Notification.id.desc()).limit(5).all()
    pending = MeasurementRequest.query.filter_by(customer_id=me().id, request_state="PENDING_VERIFICATION",
                                                 is_deleted=False).count()
    return render_template("customer/dashboard.html", customer=me(), current=current, previous=previous,
                           notes=notes, measurement=me().current_measurement, pending=pending)


@bp.route("/profile", methods=["GET", "POST"])
@role_required("customer")
def profile():
    customer = me()
    categories = CustomerCategory.query.order_by(CustomerCategory.id).all()
    if request.method == "POST":
        name = request.form.get("full_name", "").strip()
        phone = request.form.get("phone", "").strip()
        email = request.form.get("email", "").strip().lower()
        category_id = request.form.get("category_id", type=int)
        category = db.session.get(CustomerCategory, category_id) if category_id else None
        password = request.form.get("password", "")
        errors = []
        if len(name) < 3:
            errors.append("Full name must have at least 3 characters.")
        if not phone.replace("+", "").replace("-", "").isdigit() or not 7 <= len(phone) <= 15:
            errors.append("Enter a valid phone number.")
        if email and not re.fullmatch(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email):
            errors.append("Enter a valid email address.")
        if not category:
            errors.append("Select a valid customer category.")
        from app.models import Customer
        if Customer.query.filter(Customer.phone == phone, Customer.id != customer.id).first():
            errors.append("Another customer already uses this phone number.")
        if email and current_user.__class__.query.filter(
                func.lower(current_user.__class__.email) == email,
                current_user.__class__.id != current_user.id).first():
            errors.append("Another account already uses this email address.")
        if password and len(password) < 8:
            errors.append("Password must be at least 8 characters.")
        if errors:
            for error in errors:
                flash(error, "danger")
            form = {"full_name": name, "phone": phone, "email": email,
                    "address": request.form.get("address", "").strip(),
                    "category_id": category_id}
            return render_template("customer/profile.html", customer=customer,
                                   categories=categories, form=form)
        old = {"full_name": customer.full_name, "phone": customer.phone,
               "email": customer.user.email or "", "address": customer.address or "",
               "category": customer.category.name}
        customer.user.full_name = name
        customer.phone = phone
        customer.user.email = email or None
        customer.address = request.form.get("address", "").strip()
        customer.category_id = category.id
        if password:
            customer.user.set_password(password)
        new = {"full_name": name, "phone": phone, "email": email,
               "address": customer.address or "", "category": category.name}
        from app.utils.audit import changed
        o, n = changed(old, new)
        if n:
            log_action("UPDATE", "Customer", customer.id, old=o, new=n)
        db.session.commit()
        flash("Profile updated.", "success")
        return redirect(url_for("customer.profile"))
    form = {"full_name": customer.full_name, "phone": customer.phone,
            "email": customer.user.email or "", "address": customer.address or "",
            "category_id": customer.category_id}
    return render_template("customer/profile.html", customer=customer,
                           categories=categories, form=form)


@bp.route("/orders/new", methods=["GET", "POST"])
@role_required("customer")
def new_order():
    customer = me()
    garments = GarmentType.query.order_by(GarmentType.name).all()
    styles = Style.query.filter_by(is_deleted=False).order_by(Style.name).all()
    suits = [s for s in customer.reference_suits if not s.is_deleted]
    if request.method == "POST":
        errors = []
        delivery = parse_date(request.form.get("expected_delivery"))
        if not delivery or delivery < date.today():
            errors.append("Expected delivery must be today or a future date.")
        method = request.form.get("measurement_method")
        measurement = customer.current_measurement
        suit = None
        if method == "MEASUREMENTS":
            if not measurement:
                errors.append("This customer has no approved measurement version.")
        elif method == "REFERENCE_SUIT":
            suit_id = request.form.get("reference_suit_id", type=int)
            suit = db.session.get(ReferenceSuit, suit_id) if suit_id else None
            if not suit or suit.customer_id != customer.id or suit.is_deleted:
                errors.append("Select one of your reference suits.")
        else:
            errors.append("Choose a measurement method.")

        garment_id = request.form.get("garment_type_id", type=int)
        garment = db.session.get(GarmentType, garment_id) if garment_id else None
        if not garment:
            errors.append("Select a garment type.")
        style_id = request.form.get("style_id", type=int)
        style = db.session.get(Style, style_id) if style_id else None
        if request.form.get("style_id") and (not style or style.is_deleted):
            errors.append("Select a valid style.")
        quantity = request.form.get("quantity", type=int)
        if not quantity or not 1 <= quantity <= 50:
            errors.append("Quantity must be from 1 to 50.")
        try:
            reference = request.files["reference_image"]
            if not reference or not reference.filename:
                raise UploadError("Upload a garment/reference image.")
            reference_path = save_image(reference, "garments")
        except KeyError:
            reference_path = None
            errors.append("Upload a garment/reference image.")
        except UploadError as exc:
            reference_path = None
            errors.append(str(exc))
        if errors:
            for error in errors:
                flash(error, "danger")
            return render_template("customer/new_order.html", garments=garments, styles=styles,
                                   suits=suits, measurement=measurement, form=request.form,
                                   today=date.today().isoformat())
        status = get_status("Pending")
        order = Order(order_no="TMP-%s" % id(request), customer_id=customer.id,
                      expected_delivery=delivery, measurement_method=method,
                      status_id=status.id,
                      special_instructions=request.form.get("special_instructions", "").strip())
        db.session.add(order)
        db.session.flush()
        order.order_no = "TS-%d-%04d" % (date.today().year, order.id)
        db.session.add(OrderStatusHistory(order_id=order.id, new_status_id=status.id,
                                          changed_by=current_user.id, note="Submitted by customer"))
        item = OrderItem(order_id=order.id, garment_type_id=garment.id,
                         quantity=request.form.get("quantity", type=int) or 1,
                         style_id=style.id if style else None,
                         measurement_id=measurement.id if method == "MEASUREMENTS" else None,
                         reference_suit_id=suit.id if suit else None,
                         special_instructions=request.form.get("item_instructions", "").strip())
        db.session.add(item)
        db.session.flush()
        fabric = Fabric(order_item_id=item.id,
                        fabric_type=request.form.get("fabric_type", "").strip(),
                        color=request.form.get("fabric_color", "").strip(),
                        quantity_text=request.form.get("fabric_quantity", "").strip(),
                        notes=request.form.get("fabric_notes", "").strip())
        db.session.add(fabric)
        db.session.flush()
        db.session.add(GarmentReferenceImage(order_item_id=item.id, file_path=reference_path))
        log_action("CREATE", "Order", order.id,
                   new={"order_no": order.order_no, "customer_id": customer.id,
                        "garment_type": garment.name, "reference_image": reference_path})
        notify_admins("Customer order submitted",
                      "%s submitted order %s for review." % (customer.full_name, order.order_no),
                      url_for("orders.detail", order_id=order.id))
        notify(current_user.id, "Order submitted",
               "Your order %s is pending review." % order.order_no,
               url_for("customer.order_detail", order_id=order.id))
        db.session.commit()
        flash("Order %s submitted successfully." % order.order_no, "success")
        return redirect(url_for("customer.order_detail", order_id=order.id))
    return render_template("customer/new_order.html", garments=garments, styles=styles,
                           suits=suits, measurement=customer.current_measurement,
                           form={}, today=date.today().isoformat())


@bp.route("/orders")
@role_required("customer")
def orders():
    status_filter = request.args.get("status", "ALL").upper()
    query = my_orders()
    groups = {
        "PENDING": {"Pending", "Submitted", "Approved", "Assigned", "On Hold"},
        "IN_PROGRESS": {"In Progress", "Quality Check"},
        "READY_FOR_PICKUP": {"Ready for Pickup"},
        "DELIVERED": {"Delivered"},
        "REJECTED_CANCELLED": {"Rejected", "Cancelled"},
    }
    if status_filter != "ALL" and status_filter in groups:
        query = query.join(OrderStatus, Order.status_id == OrderStatus.id).filter(
            OrderStatus.name.in_(groups[status_filter]))
    filter_order = ["ALL", "PENDING", "IN_PROGRESS", "READY_FOR_PICKUP", "DELIVERED", "REJECTED_CANCELLED"]
    counts = {"ALL": my_orders().count()}
    for key, names in groups.items():
        counts[key] = my_orders().join(OrderStatus, Order.status_id == OrderStatus.id).filter(
            OrderStatus.name.in_(names)).count()
    pager = paginate(query.order_by(Order.id.desc()))
    return render_template("customer/orders.html", pager=pager, status_filter=status_filter,
                           filter_order=filter_order, counts=counts)


@bp.route("/orders/<int:order_id>")
@role_required("customer")
def order_detail(order_id):
    order = my_orders().filter_by(id=order_id).first()
    if not order:
        abort(404)
    return render_template("customer/order_detail.html", order=order)


@bp.route("/orders/<int:order_id>/change-request", methods=["GET", "POST"])
@role_required("customer")
def request_order_change(order_id):
    order = my_orders().filter_by(id=order_id).first()
    if not order:
        abort(404)
    if order.order_status.name == "Delivered":
        flash("Delivered orders cannot receive normal change requests.", "warning")
        return redirect(url_for("customer.order_detail", order_id=order.id))
    pending = OrderChangeRequest.query.filter_by(order_id=order.id, request_state="PENDING_REVIEW",
                                                 is_deleted=False).first()
    if pending and request.method == "POST":
        flash("This order already has a change request waiting for review.", "warning")
        return redirect(url_for("customer.order_detail", order_id=order.id))
    items = order.items
    fields = request.form.getlist("change_fields") if request.method == "POST" else []
    if request.method == "POST":
        reason = request.form.get("reason", "").strip()
        item_id = request.form.get("item_id", type=int)
        item = next((row for row in items if row.id == item_id), None)
        selected = set(fields)
        allowed = {"special_instructions", "garment_type", "style", "reference_image", "fabric_type", "color",
                   "fabric_quantity", "fabric_notes"}
        errors = []
        if not reason:
            errors.append("Explain why you are requesting these changes.")
        if not selected or not selected.issubset(allowed):
            errors.append("Select at least one order detail to change.")
        needs_item = selected.intersection({"garment_type", "style", "reference_image", "fabric_type", "color",
                                             "fabric_quantity", "fabric_notes"})
        if needs_item and not item:
            errors.append("Select the garment item you want changed.")
        previous, requested = {}, {}
        if "special_instructions" in selected:
            previous["special_instructions"] = order.special_instructions or ""
            requested["special_instructions"] = request.form.get("special_instructions", "").strip()
        if item:
            if "reference_image" in selected:
                old_reference = item.reference_images[0].file_path if item.reference_images else (
                    item.reference_suit.images[0].file_path if item.reference_suit and item.reference_suit.images else "")
                previous["reference_image"] = old_reference
                try:
                    replacement = request.files["reference_image"]
                    if not replacement or not replacement.filename:
                        errors.append("Upload a replacement garment/reference image.")
                    else:
                        requested["reference_image"] = save_image(replacement, "garment-replacements")
                except KeyError:
                    errors.append("Upload a replacement garment/reference image.")
                except UploadError as exc:
                    errors.append(str(exc))
                previous["item_id"] = item.id
                requested["item_id"] = item.id
            if "garment_type" in selected:
                try:
                    garment_id = request.form.get("garment_type_id", type=int)
                    garment = db.session.get(GarmentType, garment_id) if garment_id else None
                except ValueError:
                    garment = None
                if not garment:
                    errors.append("Select a valid garment type.")
                else:
                    previous["garment_type"] = item.garment_type.name
                    previous["garment_type_id"] = item.garment_type_id
                    requested["garment_type_id"] = garment.id
                    requested["garment_type"] = garment.name
            if "style" in selected:
                style_raw = request.form.get("style_id", "").strip()
                style_id = request.form.get("style_id", type=int)
                style = db.session.get(Style, style_id) if style_id else None
                if style_raw and style_id is None:
                    errors.append("Select a valid style.")
                if style_id and (not style or style.is_deleted):
                    errors.append("Select a valid style.")
                else:
                    previous["style"] = item.style.name if item.style else ""
                    previous["style_id"] = item.style_id
                    requested["style_id"] = style.id if style else None
                    requested["style"] = style.name if style else ""
            fabric = item.fabrics[0] if item.fabrics else None
            if "fabric_type" in selected:
                previous["fabric_type"] = fabric.fabric_type if fabric and fabric.fabric_type else ""
                requested["fabric_type"] = request.form.get("fabric_type", "").strip()
                if len(requested["fabric_type"]) > 60:
                    errors.append("Fabric type must be at most 60 characters.")
            if "color" in selected:
                previous["color"] = fabric.color if fabric and fabric.color else ""
                requested["color"] = request.form.get("color", "").strip()
                if len(requested["color"]) > 40:
                    errors.append("Fabric color must be at most 40 characters.")
            if "fabric_quantity" in selected:
                previous["fabric_quantity"] = fabric.quantity_text if fabric and fabric.quantity_text else ""
                requested["fabric_quantity"] = request.form.get("fabric_quantity", "").strip()
                if len(requested["fabric_quantity"]) > 40:
                    errors.append("Fabric quantity must be at most 40 characters.")
            if "fabric_notes" in selected:
                previous["fabric_notes"] = fabric.notes if fabric and fabric.notes else ""
                requested["fabric_notes"] = request.form.get("fabric_notes", "").strip()
                if len(requested["fabric_notes"]) > 255:
                    errors.append("Fabric notes must be at most 255 characters.")
            if needs_item:
                previous["item_id"] = item.id
                requested["item_id"] = item.id
        if previous and all(previous.get(key) == requested.get(key)
                            for key in previous if key != "item_id"):
            errors.append("At least one requested value must be different from the current order.")
        if errors:
            for error in errors:
                flash(error, "danger")
            return render_template("customer/order_change_form.html", order=order, items=items,
                                   garments=GarmentType.query.order_by(GarmentType.name).all(),
                                   styles=Style.query.filter_by(is_deleted=False).order_by(Style.name).all(),
                                   form=request.form, selected_fields=fields)
        assignee = order.assigned_employee.user_id if order.assigned_employee else None
        change = OrderChangeRequest(order_id=order.id, customer_id=me().id, assigned_to=assignee,
                                    request_state="PENDING_REVIEW", reason=reason,
                                    previous_values=json.dumps(previous), requested_values=json.dumps(requested))
        db.session.add(change)
        db.session.flush()
        log_action("CREATE", "OrderChangeRequest", change.id,
                   new={"order_id": order.id, "request_state": change.request_state,
                        "previous": previous, "requested": requested, "reason": reason})
        link = url_for("orders.review_change_request", request_id=change.id)
        msg = "%s requested changes to order %s. Please review." % (me().full_name, order.order_no)
        if assignee:
            notify(assignee, "Order change request", msg, link)
        else:
            notify_admins("Order change request", msg, link)
        notify(current_user.id, "Change request submitted",
               "Your request for order %s is waiting for staff review." % order.order_no,
               url_for("customer.order_detail", order_id=order.id))
        db.session.commit()
        flash("Your request was submitted for staff review.", "success")
        return redirect(url_for("customer.order_detail", order_id=order.id))
    return render_template("customer/order_change_form.html", order=order, items=items,
                           garments=GarmentType.query.order_by(GarmentType.name).all(),
                           styles=Style.query.filter_by(is_deleted=False).order_by(Style.name).all(),
                           form={}, selected_fields=[])


@bp.route("/measurements")
@role_required("customer")
def measurements():
    versions = sorted([m for m in me().measurements if not m.is_deleted],
                      key=lambda m: m.version_no, reverse=True)
    reqs = sorted([r for r in me().measurement_requests if not r.is_deleted], key=lambda r: r.id, reverse=True)
    return render_template("customer/measurements.html", versions=versions, reqs=reqs)


@bp.route("/measurements/request", methods=["GET", "POST"])
@role_required("customer")
def request_measurement():
    customer = me()
    template = MeasurementTemplate.query.filter_by(category_id=customer.category_id).one()
    units = MeasurementUnit.query.all()
    base_id = request.args.get("measurement_id", type=int) if request.method == "GET" else request.form.get(
        "base_measurement_id", type=int)
    base = None
    if base_id:
        base = db.session.get(Measurement, base_id)
        if not base or base.customer_id != customer.id or base.is_deleted:
            abort(404)
    pending = MeasurementRequest.query.filter_by(customer_id=customer.id, request_state="PENDING_VERIFICATION",
                                                 is_deleted=False).first()
    if pending:
        flash("You already have a request waiting for verification.", "warning")
        return redirect(url_for("customer.measurements"))
    if request.method == "POST":
        values, errors = parse_measurements(request.form, template.fields)
        unit_id = request.form.get("unit_id", type=int)
        unit = db.session.get(MeasurementUnit, unit_id) if unit_id else None
        if not unit:
            errors.append("Select a measurement unit.")
        if base and unit and base.unit_id != unit.id:
            errors.append("An update request must keep the selected measurement version's unit.")
        if errors:
            for e in errors:
                flash(e, "danger")
            prefill = {field.id: request.form.get("f_%d" % field.id, "") for field in template.fields}
            return render_template("customer/request_form.html", template=template, units=units,
                                   values=prefill, form={**request.form, "unit_id": base.unit_id if base else
                                                        request.form.get("unit_id")}, base=base)
        if base:
            for field_id, number in base.value_map().items():
                values.setdefault(field_id, number)
        # Reviewer = employee currently assigned to the customer's latest open order (if any)
        open_order = (my_orders().join(Order.order_status).filter(Order.assigned_employee_id.isnot(None),
                      OrderStatus.name != "Delivered").order_by(Order.id.desc()).first())
        assignee = open_order.assigned_employee.user_id if open_order else None
        req = MeasurementRequest(customer_id=customer.id, template_id=template.id, unit_id=unit.id,
                                 request_type="UPDATE" if base else "NEW",
                                 base_measurement_id=base.id if base else None,
                                 assigned_to=assignee, request_state="PENDING_VERIFICATION",
                                 customer_note=request.form.get("customer_note", "").strip())
        db.session.add(req)
        db.session.flush()
        for field_id, number in values.items():
            db.session.add(MeasurementRequestValue(request_id=req.id, field_id=field_id, value=number))
        log_action("CREATE", "MeasurementRequest", req.id,
                   new={"customer_id": customer.id, "request_state": req.request_state, "fields": len(values)})
        link = url_for("measurements.review_request", request_id=req.id)
        request_label = "measurement update" if base else "new measurements"
        text = "%s submitted %s for verification." % (customer.full_name, request_label)
        if assignee:
            notify(assignee, "Measurement request", text, link)
        else:
            notify_admins("Measurement request", text, link)
        notify(current_user.id, "Request submitted",
               "Your %s are waiting for verification." % request_label,
               url_for("customer.measurements"))
        db.session.commit()
        flash("Request submitted. A tailor will verify your measurements.", "success")
        return redirect(url_for("customer.measurements"))
    return render_template("customer/request_form.html", template=template, units=units,
                           values=base.value_map() if base else {},
                           form={"unit_id": base.unit_id} if base else {}, base=base)


@bp.route("/measurements/<int:measurement_id>/delete-request", methods=["POST"])
@role_required("customer")
def request_measurement_deletion(measurement_id):
    customer = me()
    measurement = db.session.get(Measurement, measurement_id)
    if not measurement or measurement.customer_id != customer.id or measurement.is_deleted:
        abort(404)
    pending = MeasurementRequest.query.filter_by(customer_id=customer.id, request_state="PENDING_VERIFICATION",
                                                 is_deleted=False).first()
    if pending:
        flash("You already have a request waiting for verification.", "warning")
        return redirect(url_for("customer.measurements"))
    open_order = (my_orders().join(Order.order_status).filter(Order.assigned_employee_id.isnot(None),
                  OrderStatus.name != "Delivered").order_by(Order.id.desc()).first())
    assignee = open_order.assigned_employee.user_id if open_order else None
    req = MeasurementRequest(customer_id=customer.id, template_id=measurement.template_id,
                             unit_id=measurement.unit_id, request_type="DELETE",
                             base_measurement_id=measurement.id, assigned_to=assignee,
                             request_state="PENDING_VERIFICATION",
                             customer_note="Customer requested deletion of measurement version %d." %
                                           measurement.version_no)
    db.session.add(req)
    db.session.flush()
    log_action("CREATE", "MeasurementRequest", req.id,
               new={"request_type": "DELETE", "measurement_id": measurement.id})
    link = url_for("measurements.review_request", request_id=req.id)
    message = "%s requested deletion of measurement version %d. Please review." % (
        customer.full_name, measurement.version_no)
    if assignee:
        notify(assignee, "Measurement deletion request", message, link)
    else:
        notify_admins("Measurement deletion request", message, link)
    notify(current_user.id, "Deletion request submitted",
           "Your measurement deletion request is waiting for employee verification.",
           url_for("customer.measurements"))
    db.session.commit()
    flash("Deletion request submitted for verification.", "success")
    return redirect(url_for("customer.measurements"))


@bp.route("/gallery")
@role_required("customer")
def gallery():
    categories = StyleCategory.query.order_by(StyleCategory.id).all()
    selected = request.args.get("category", type=int)
    children_category_id = next((category.id for category in categories
                                 if "child" in category.name.lower()), None)
    query = Style.query.filter_by(is_deleted=False)
    if selected:
        query = query.filter_by(category_id=selected)
    return render_template("customer/gallery.html", categories=categories, selected=selected,
                           children_category_id=children_category_id,
                           pager=paginate(query.order_by(Style.id.desc())))


@bp.route("/gallery/<int:style_id>/request", methods=["GET", "POST"])
@role_required("customer")
def request_style(style_id):
    style = db.session.get(Style, style_id)
    if not style or style.is_deleted:
        abort(404)
    customer = me()
    measurements = [m for m in customer.measurements if not m.is_deleted]
    eligible_orders = [o for o in my_orders().all()
                       if o.order_status.name not in ("Delivered", "Cancelled", "Rejected")]
    garments = GarmentType.query.order_by(GarmentType.name).all()
    if request.method == "POST":
        request_type = request.form.get("request_type", "")
        errors = []
        measurement_id = request.form.get("measurement_id", type=int)
        measurement = db.session.get(Measurement, measurement_id) if measurement_id else None
        garment_type_id = request.form.get("garment_type_id", type=int)
        garment_type = db.session.get(GarmentType, garment_type_id) if garment_type_id else None
        existing_order = None
        reference_path = None
        if request_type == "NEW":
            if not measurement or measurement.customer_id != customer.id or measurement.is_deleted:
                errors.append("Select an approved measurement version.")
            if not garment_type:
                errors.append("Select a garment type.")
            try:
                reference_path = save_image(request.files["reference_image"], "style-requests")
            except (KeyError, UploadError) as exc:
                errors.append("Upload a valid garment/reference image." if isinstance(exc, KeyError)
                              else str(exc))
        elif request_type == "EXISTING":
            order_id = request.form.get("existing_order_id", type=int)
            existing_order = db.session.get(Order, order_id) if order_id else None
            if (not existing_order or existing_order.customer_id != customer.id or existing_order.is_deleted
                    or existing_order.order_status.name in ("Delivered", "Cancelled", "Rejected")):
                errors.append("Select an eligible existing order.")
            else:
                for item in existing_order.items:
                    if item.reference_images:
                        reference_path = item.reference_images[0].file_path
                        break
                    if item.reference_suit and item.reference_suit.images:
                        reference_path = item.reference_suit.images[0].file_path
                if not reference_path:
                    errors.append("The selected order has no valid garment reference image.")
                if existing_order.items and existing_order.items[0].measurement_id:
                    measurement = existing_order.items[0].measurement
                else:
                    errors.append("The selected order has no valid measurement version.")
        else:
            errors.append("Choose whether this is a new garment or an existing garment.")
        if existing_order and existing_order.order_status.name == "Delivered":
            errors.append("Delivered orders require a new garment order instead.")
        if errors:
            for error in errors:
                flash(error, "danger")
            return render_template("customer/style_request_form.html", style=style, garments=garments,
                                   measurements=measurements, eligible_orders=eligible_orders,
                                   form=request.form)
        sr = StyleRequest(customer_id=customer.id, style_id=style.id,
                          request_type=request_type,
                          existing_order_id=existing_order.id if existing_order else None,
                          garment_type_id=garment_type.id if garment_type else
                          (existing_order.items[0].garment_type_id if existing_order and existing_order.items else None),
                          measurement_id=measurement.id if measurement else None,
                          reference_image_path=reference_path,
                          fabric_type=request.form.get("fabric_type", "").strip(),
                          fabric_color=request.form.get("fabric_color", "").strip(),
                          fabric_quantity=request.form.get("fabric_quantity", "").strip(),
                          fabric_notes=request.form.get("fabric_notes", "").strip(),
                          note=request.form.get("note", "").strip()[:250],
                          request_state="SUBMITTED")
        db.session.add(sr)
        db.session.flush()
        sr.request_no = "SR-%04d" % sr.id
        log_action("CREATE", "StyleRequest", sr.id,
                   new={"request_no": sr.request_no, "customer_id": customer.id, "style": style.code,
                        "request_type": request_type, "order_id": existing_order.id if existing_order else None})
        notify_admins("Style request submitted",
                      "%s submitted %s for review (%s)." % (customer.full_name, sr.request_no, style.name),
                      url_for("admin.style_request_detail", request_id=sr.id))
        notify(current_user.id, "Style request submitted",
               "%s is waiting for Admin review." % sr.request_no,
               url_for("customer.gallery"))
        db.session.commit()
        flash("%s submitted for Admin review." % sr.request_no, "success")
        return redirect(url_for("customer.gallery"))
    return render_template("customer/style_request_form.html", style=style, garments=garments,
                           measurements=measurements, eligible_orders=eligible_orders, form={})
