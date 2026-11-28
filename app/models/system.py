"""Notifications and the audit log."""
import json

from app import db
from app.models.base import BaseModel


class Notification(BaseModel):
    __tablename__ = "notifications"
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    title = db.Column(db.String(100), nullable=False)
    message = db.Column(db.String(255), nullable=False)
    link = db.Column(db.String(255))
    is_read = db.Column(db.Boolean, default=False)


class AuditLog(BaseModel):
    """Who did what, to which record, with old and new values."""
    __tablename__ = "audit_logs"
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    user_role = db.Column(db.String(30))
    action = db.Column(db.String(20), nullable=False)       # CREATE / UPDATE / DELETE / STATUS_CHANGE
    entity_type = db.Column(db.String(50), nullable=False)  # Customer, Order, Measurement ...
    record_id = db.Column(db.Integer)
    old_values = db.Column(db.Text)                         # JSON text
    new_values = db.Column(db.Text)                         # JSON text

    user = db.relationship("User", foreign_keys=[user_id])

    @property
    def old(self):
        return json.loads(self.old_values) if self.old_values else {}

    @property
    def new(self):
        return json.loads(self.new_values) if self.new_values else {}

    @property
    def changes(self):
        """List of (field, old, new) rows for display."""
        keys = list(dict.fromkeys(list(self.old) + list(self.new)))
        return [(k, self.old.get(k, "-"), self.new.get(k, "-")) for k in keys]
