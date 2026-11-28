"""In-app notifications."""
from app import db
from app.models import Notification, User, Role


def notify(user_id, title, message, link=None):
    if user_id:
        db.session.add(Notification(user_id=user_id, title=title, message=message, link=link))


def notify_admins(title, message, link=None):
    admins = User.query.join(Role).filter(Role.name == "admin", User.is_deleted.is_(False)).all()
    for admin in admins:
        notify(admin.id, title, message, link)
