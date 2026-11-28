"""BaseModel: the audit columns required on EVERY table."""
from datetime import datetime, timezone

from flask import has_request_context
from flask_login import current_user

from app import db


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def current_user_id():
    """Id of the logged-in user (None for scripts such as the seeder)."""
    if has_request_context() and current_user and current_user.is_authenticated:
        return current_user.id
    return None


class BaseModel(db.Model):
    """Abstract parent: every model inherits these columns automatically."""
    __abstract__ = True

    id = db.Column(db.Integer, primary_key=True)
    created_at = db.Column(db.DateTime, default=utcnow)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow)
    created_by = db.Column(db.Integer, default=current_user_id)          # user id
    updated_by = db.Column(db.Integer, default=current_user_id, onupdate=current_user_id)
    status = db.Column(db.String(20), default="active")                  # active / inactive
    is_deleted = db.Column(db.Boolean, default=False, nullable=False)    # soft delete flag
    deleted_by = db.Column(db.Integer)
    deleted_at = db.Column(db.DateTime)

    def soft_delete(self):
        """Never remove rows: mark them deleted so history is preserved."""
        self.is_deleted = True
        self.status = "inactive"
        self.deleted_by = current_user_id()
        self.deleted_at = utcnow()
