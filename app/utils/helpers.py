"""Small shared helpers."""
from datetime import date
import math

from flask import current_app, request

from app import db
from app.models import (Customer, Employee, Order, OrderStatus, MeasurementField, Role)


def get_status(name):
    return OrderStatus.query.filter_by(name=name).one()


def get_role(name):
    return Role.query.filter_by(name=name).one()


def next_code(prefix, model, column):
    """CUS-0001 style codes. Counts ALL rows (deleted too) so codes never repeat."""
    last = db.session.query(db.func.max(model.id)).scalar() or 0
    return "%s-%04d" % (prefix, last + 1)


def page_number():
    try:
        return max(int(request.args.get("page", 1)), 1)
    except (TypeError, ValueError):
        return 1


def paginate(query):
    return query.paginate(page=page_number(), per_page=current_app.config["PER_PAGE"], error_out=False)


def parse_date(text):
    try:
        return date.fromisoformat(text)
    except (TypeError, ValueError):
        return None


def parse_measurements(form, fields):
    """Read f_<field id> inputs. Returns (values dict, list of error messages)."""
    values, errors = {}, []
    for field in fields:
        raw = (form.get("f_%d" % field.id) or "").strip()
        if not raw:
            if field.is_required:
                errors.append("%s is required." % field.label)
            continue
        try:
            number = float(raw)
        except ValueError:
            errors.append("%s must be a number." % field.label)
            continue
        if not math.isfinite(number) or number <= 0 or number > 300:
            errors.append("%s must be between 0 and 300." % field.label)
            continue
        values[field.id] = number
    return values, errors


def count_group(query, names):
    """Count orders whose status name is in `names` (query is an Order query)."""
    return query.join(OrderStatus, Order.status_id == OrderStatus.id).filter(
        OrderStatus.name.in_(names)).count()
