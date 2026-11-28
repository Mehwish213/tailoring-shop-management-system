"""Server-side role protection. Hiding a button is NOT security; this is."""
from functools import wraps

from flask import abort
from flask_login import current_user


def role_required(*roles):
    """Usage: @role_required('admin', 'employee') above a route function."""
    def decorator(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            if not current_user.is_authenticated:
                from app import login_manager
                return login_manager.unauthorized()
            if current_user.role_name not in roles:
                abort(403)
            return view(*args, **kwargs)
        return wrapper
    return decorator
