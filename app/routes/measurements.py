"""Measurements (versioned), customer measurement requests, reference suits."""
from datetime import date

from flask import Blueprint, abort, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_

from app import db
from app.models import (Customer, GarmentType, Measurement, MeasurementRequest, MeasurementTemplate,
                        Order, OrderItem, OrderStatus,
                        MeasurementUnit, MeasurementValue, ReferenceSuit, ReferenceSuitImage, utcnow)
from app.utils.audit import log_action, snapshot
from app.utils.decorators import role_required
from app.utils.helpers import paginate, parse_measurements
from app.utils.notify import notify
from app.utils.uploads import UploadError, save_many

bp = Blueprint("measurements", __name__, url_prefix="/measurements")


def get_customer(customer_id):
    customer = db.session.get(Customer, customer_id)
    if not customer or customer.is_deleted:
        abort(404)
    return customer


def template_for(customer):
    return MeasurementTemplate.query.filter_by(category_id=customer.category_id).one()


def create_version(customer, template, unit_id, values, notes, source):
    """Create a NEW measurement version. Older versions are never modified except
    the is_current flag, so the full history stays available."""
    last = db.session.query(db.func.max(Measurement.version_no)).filter_by(
        customer_id=customer.id).scalar() or 0
    Measurement.query.filter_by(customer_id=customer.id, is_current=True).update({"is_current": False})
    m = Measurement(customer_id=customer.id, template_id=template.id, unit_id=unit_id,
                    version_no=last + 1, is_current=True, measured_by=current_user.id,
                    measured_on=date.today(), source=source, notes=notes)
    db.session.add(m)
    db.session.flush()
    by_id = {f.id: f.label for f in template.fields}
    for field_id, number in values.items():
        db.session.add(MeasurementValue(measurement_id=m.id, field_id=field_id, value=number))
    new = snapshot(m, only={"customer_id", "version_no", "unit_id", "source", "notes"})
    new["values"] = {by_id[k]: v for k, v in values.items()}
    log_action("CREATE", "Measurement", m.id, new=new)
    return m


@bp.route("/new/<int:customer_id>", methods=["GET", "POST"])
@role_required("admin", "employee")
def new_measurement(customer_id):
    customer = get_customer(customer_id)
    template = template_for(customer)
    units = MeasurementUnit.query.all()
    current = customer.current_measurement
    if request.method == "POST":
        values, errors = parse_measurements(request.form, template.fields)
        unit_id = request.form.get("unit_id", type=int)
        unit = db.session.get(MeasurementUnit, unit_id) if unit_id else None
        if not unit:
            errors.append("Select a measurement unit.")
        if errors:
            for e in errors:
                flash(e, "danger")
        else:
            m = create_version(customer, template, unit.id, values,
                               request.form.get("notes", "").strip(), "STAFF")
            notify(customer.user_id, "Measurements saved",
                   "Your measurements were recorded (version %d)." % m.version_no,
                   url_for("customer.measurements"))
            db.session.commit()
            flash("Measurement version %d saved. Previous versions are kept." % m.version_no, "success")
            return redirect(url_for("measurements.view", measurement_id=m.id))
        prefill = {field.id: request.form.get("f_%d" % field.id, "") for field in template.fields}
        unit_id = request.form.get("unit_id", type=int)
        notes = request.form.get("notes", "")
    else:
        prefill = current.value_map() if current else {}
        unit_id = current.unit_id if current else None
        notes = current.notes if current else ""
    return render_template("staff/measurement_form.html", customer=customer, template=template,
                           units=units, values=prefill, unit_id=unit_id, notes=notes, current=current)


@bp.route("/<int:measurement_id>")
@login_required
def view(measurement_id):
    m = db.session.get(Measurement, measurement_id)
    if not m:
        abort(404)
    if current_user.role_name == "customer" and m.customer.user_id != current_user.id:
        abort(403)
    if m.is_deleted and not OrderItem.query.filter_by(measurement_id=m.id).first():
        abort(404)
    return render_template("staff/measurement_view.html", m=m)


# ---------------------------------------------------------------- requests (staff side)
@bp.route("/requests")
@role_required("admin", "employee")
def requests_list():
    state = request.args.get("state", "ALL")
    query = MeasurementRequest.query.filter_by(is_deleted=False)
    if state != "ALL":
        query = query.filter_by(request_state=state)
    if current_user.role_name == "employee":
        query = query.filter(or_(MeasurementRequest.assigned_to == current_user.id,
                                 MeasurementRequest.assigned_to.is_(None)))
    return render_template("staff/requests.html", pager=paginate(query.order_by(MeasurementRequest.id.desc())),
                           state=state)


@bp.route("/requests/<int:request_id>", methods=["GET", "POST"])
@role_required("admin", "employee")
def review_request(request_id):
    req = db.session.get(MeasurementRequest, request_id)
    if not req or req.is_deleted:
        abort(404)
    if current_user.role_name == "employee" and req.assigned_to not in (None, current_user.id):
        abort(403)
    template = req.template
    pending = req.request_state == "PENDING_VERIFICATION"

    if request.method == "POST":
        if not pending:
            flash("This request was already reviewed.", "warning")
            return redirect(url_for("measurements.review_request", request_id=req.id))
        action = request.form.get("action")
        note = request.form.get("review_note", "").strip()
        old_state = req.request_state
        if action == "approve":
            if req.request_type == "DELETE":
                measurement = req.base_measurement
                in_use = (OrderItem.query.join(Order).join(OrderStatus, Order.status_id == OrderStatus.id)
                          .filter(OrderItem.measurement_id == measurement.id, Order.is_deleted.is_(False),
                                  OrderStatus.name != "Delivered").first())
                if in_use:
                    flash("This measurement version is used by active order %s and cannot be deleted." %
                          in_use.order.order_no, "danger")
                    return redirect(url_for("measurements.review_request", request_id=req.id))
                measurement.soft_delete()
                if measurement.is_current:
                    measurement.is_current = False
                    replacement = (Measurement.query.filter_by(customer_id=req.customer_id, is_deleted=False)
                                   .filter(Measurement.id != measurement.id)
                                   .order_by(Measurement.version_no.desc()).first())
                    if replacement:
                        replacement.is_current = True
                req.request_state = "APPROVED"
                log_action("DELETE", "Measurement", measurement.id,
                           old={"version_no": measurement.version_no, "is_current": True})
                msg = "Your request to delete measurement version %d was approved." % measurement.version_no
            else:
                approval_values = request.form.to_dict(flat=True)
                submitted_values = req.value_map()
                for field in template.fields:
                    key = "f_%d" % field.id
                    if not str(approval_values.get(key, "")).strip() and field.id in submitted_values:
                        approval_values[key] = str(submitted_values[field.id])
                values, errors = parse_measurements(approval_values, template.fields)
                if errors:
                    for e in errors:
                        flash(e, "danger")
                    return redirect(url_for("measurements.review_request", request_id=req.id))
                m = create_version(req.customer, template, req.unit_id, values,
                                   request.form.get("notes", req.customer_note or "").strip(), "CUSTOMER_REQUEST")
                req.request_state, req.measurement_id = "APPROVED", m.id
                msg = "Your measurement request was verified and saved as version %d." % m.version_no
        elif action == "reject":
            if not note:
                flash("Please write a reason for rejecting.", "danger")
                return redirect(url_for("measurements.review_request", request_id=req.id))
            req.request_state = "REJECTED"
            msg = "Your measurement request was rejected: %s" % note[:150]
        else:
            flash("Choose either approve or reject.", "danger")
            return redirect(url_for("measurements.review_request", request_id=req.id))
        req.reviewed_by, req.reviewed_at, req.review_note = current_user.id, utcnow(), note
        if req.assigned_to is None:
            req.assigned_to = current_user.id
        log_action("STATUS_CHANGE", "MeasurementRequest", req.id,
                   old={"request_state": old_state},
                   new={"request_state": req.request_state, "request_type": req.request_type, "note": note})
        notify(req.customer.user_id, "Measurement request " + req.request_state.lower(), msg,
               url_for("customer.measurements"))
        db.session.commit()
        flash("Request %s." % req.request_state.lower(), "success")
        return redirect(url_for("measurements.requests_list"))
    return render_template("staff/request_review.html", req=req, template=template, pending=pending,
                           values=req.value_map(),
                           previous=req.base_measurement.value_map() if req.base_measurement else {})


# ---------------------------------------------------------------- reference suits
@bp.route("/reference/new/<int:customer_id>", methods=["GET", "POST"])
@role_required("admin", "employee")
def new_reference(customer_id):
    customer = get_customer(customer_id)
    garments = GarmentType.query.order_by(GarmentType.name).all()
    if request.method == "POST":
        f = request.form
        title = f.get("title", "").strip()
        garment_id = f.get("garment_type_id", type=int)
        garment = db.session.get(GarmentType, garment_id) if garment_id else None
        errors = []
        if len(title) < 3:
            errors.append("Give the reference suit a title (min 3 characters).")
        if not garment:
            errors.append("Select the suit category.")
        images = [i for i in request.files.getlist("images") if i and i.filename]
        if not images:
            errors.append("Upload at least one picture of the reference suit.")
        if errors:
            for e in errors:
                flash(e, "danger")
            return render_template("staff/reference_form.html", customer=customer, garments=garments, form=f)
        try:
            paths = save_many(images, "reference")
        except UploadError as exc:
            flash(str(exc), "danger")
            return render_template("staff/reference_form.html", customer=customer, garments=garments, form=f)
        suit = ReferenceSuit(customer_id=customer.id, garment_type_id=garment.id, title=title,
                             description=f.get("description", "").strip(),
                             fitting_notes=f.get("fitting_notes", "").strip())
        db.session.add(suit)
        db.session.flush()
        for p in paths:
            db.session.add(ReferenceSuitImage(suit_id=suit.id, file_path=p))
        new = snapshot(suit, only={"customer_id", "title", "garment_type_id", "description", "fitting_notes"})
        new["images"] = len(paths)
        log_action("CREATE", "ReferenceSuit", suit.id, new=new)
        db.session.commit()
        flash("Reference suit saved.", "success")
        return redirect(url_for("measurements.view_reference", suit_id=suit.id))
    return render_template("staff/reference_form.html", customer=customer, garments=garments, form={})


@bp.route("/reference/<int:suit_id>")
@login_required
def view_reference(suit_id):
    suit = db.session.get(ReferenceSuit, suit_id)
    if not suit or suit.is_deleted:
        abort(404)
    if current_user.role_name == "customer" and suit.customer.user_id != current_user.id:
        abort(403)
    return render_template("staff/reference_view.html", suit=suit)
