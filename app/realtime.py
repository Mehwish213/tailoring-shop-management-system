"""Authenticated WebSocket connections and committed notification delivery."""
from flask_login import current_user
from flask_socketio import join_room
from sqlalchemy import event
from sqlalchemy.orm import Session

from app import socketio
from app.models import Notification


@socketio.on("connect")
def connect_notifications(_auth=None):
    if not current_user.is_authenticated:
        return False
    join_room("user:%s" % current_user.get_id())


@event.listens_for(Session, "before_flush")
def collect_new_notifications(session, _flush_context, _instances):
    pending = session.info.setdefault("realtime_notifications", {})
    for notification in session.new:
        if isinstance(notification, Notification):
            pending[id(notification)] = notification


@event.listens_for(Session, "after_commit")
def deliver_committed_notifications(session):
    pending = session.info.pop("realtime_notifications", {})
    for notification in pending.values():
        socketio.emit("notification:new", {
            "id": notification.id,
            "title": notification.title,
            "message": notification.message,
            "link": notification.link,
            "created_at": notification.created_at.isoformat() if notification.created_at else "",
        }, to="user:%s" % notification.user_id)


@event.listens_for(Session, "after_rollback")
def discard_rolled_back_notifications(session):
    session.info.pop("realtime_notifications", None)
