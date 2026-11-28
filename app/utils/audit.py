"""Audit logging: ONE helper used by every module.

The actor (user + role) is read from the logged-in session on the server,
never from form data, so it cannot be faked from the browser.
"""
import json
from datetime import date, datetime

from flask_login import current_user

from app import db
from app.models import AuditLog
from app.models.base import current_user_id

SKIP = {"created_at", "updated_at", "created_by", "updated_by", "deleted_at", "deleted_by",
        "password_hash"}


def snapshot(obj, only=None):
    """Plain dict of a model's column values (JSON friendly)."""
    data = {}
    for col in obj.__table__.columns:
        if col.name in SKIP or (only and col.name not in only):
            continue
        value = getattr(obj, col.name)
        if isinstance(value, (date, datetime)):
            value = value.isoformat()
        data[col.name] = value
    return data


def log_action(action, entity_type, record_id, old=None, new=None):
    """Add an audit row to the session. The caller commits (same transaction)."""
    uid = current_user_id()
    role = current_user.role_name if uid else "system"
    db.session.add(AuditLog(
        user_id=uid, user_role=role, action=action, entity_type=entity_type,
        record_id=record_id,
        old_values=json.dumps(old, default=str) if old else None,
        new_values=json.dumps(new, default=str) if new else None,
    ))


def changed(old, new):
    """Keep only the fields that really changed (for UPDATE logs)."""
    keys = [k for k in new if old.get(k) != new.get(k)]
    return {k: old.get(k) for k in keys}, {k: new[k] for k in keys}
