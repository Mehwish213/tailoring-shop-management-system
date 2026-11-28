"""Audit log viewer - admin only."""
from datetime import datetime, time, timedelta

from flask import Blueprint, flash, render_template, request

from app.models import AuditLog, User
from app.utils.decorators import role_required
from app.utils.helpers import paginate, parse_date

bp = Blueprint("audit", __name__, url_prefix="/admin/audit")


@bp.route("/")
@role_required("admin")
def logs():
    action = request.args.get("action", "")
    entity = request.args.get("entity", "")
    user_id = request.args.get("user_id", type=int)
    date_from = request.args.get("date_from", "")
    date_to = request.args.get("date_to", "")
    query = AuditLog.query
    if action:
        query = query.filter_by(action=action)
    if entity:
        query = query.filter_by(entity_type=entity)
    if user_id:
        query = query.filter_by(user_id=user_id)
    start = parse_date(date_from) if date_from else None
    end = parse_date(date_to) if date_to else None
    if date_from and not start:
        flash("The start date is invalid.", "warning")
        date_from = ""
    if date_to and not end:
        flash("The end date is invalid.", "warning")
        date_to = ""
    if start and end and start > end:
        flash("The start date must not be after the end date.", "warning")
        start = end = None
        date_from = date_to = ""
    if start:
        query = query.filter(AuditLog.created_at >= datetime.combine(start, time.min))
    if end:
        query = query.filter(AuditLog.created_at < datetime.combine(end + timedelta(days=1), time.min))
    entities = [e[0] for e in AuditLog.query.with_entities(AuditLog.entity_type).distinct().order_by(
        AuditLog.entity_type).all()]
    users = User.query.filter(User.id.in_(
        AuditLog.query.with_entities(AuditLog.user_id).filter(AuditLog.user_id.isnot(None)).distinct()
    )).order_by(User.full_name).all()
    return render_template("admin/audit.html", pager=paginate(query.order_by(AuditLog.id.desc())),
                           action=action, entity=entity, user_id=user_id, entities=entities, users=users,
                           actions=["CREATE", "UPDATE", "DELETE", "STATUS_CHANGE"],
                           date_from=date_from, date_to=date_to)
