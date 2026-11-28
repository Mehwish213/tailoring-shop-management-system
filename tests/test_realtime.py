"""Authenticated live notification delivery tests."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from flask import Flask
from app import create_app, db
from app.realtime import connect_notifications
from app.models import Notification, User
from config import TestConfig
from seed import seed


class RealtimeNotificationTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestConfig)
        with self.app.app_context():
            db.create_all()
            seed()

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.drop_all()

    def test_socket_connections_are_authenticated_and_user_scoped(self):
        with patch("app.realtime.current_user", SimpleNamespace(is_authenticated=False)):
            self.assertFalse(connect_notifications())

        with patch("app.realtime.current_user", SimpleNamespace(
            is_authenticated=True, get_id=lambda: "42"
        )), patch("app.realtime.join_room") as join_room:
            self.assertIsNone(connect_notifications())
            join_room.assert_called_once_with("user:42")

    def test_committed_notifications_are_pushed_to_each_role_room(self):
        for username, password in (
            ("admin", "admin123"),
            ("tailor1", "tailor123"),
            ("cust1", "cust123"),
        ):
            with self.subTest(role=username), self.app.app_context(), \
                    patch("app.realtime.socketio.emit") as emit:
                user = User.query.filter_by(username=username).one()
                db.session.add(Notification(
                    user_id=user.id,
                    title="Live update",
                    message="Your order changed.",
                    link="/",
                ))
                db.session.commit()
                emit.assert_called_once()
                args, kwargs = emit.call_args
                self.assertEqual(args[0], "notification:new")
                self.assertEqual(args[1]["title"], "Live update")
                self.assertEqual(kwargs["to"], "user:%s" % user.id)

    def test_unrelated_connection_errors_use_normal_flask_handler(self):
        error = ConnectionError("unrelated connection failure")
        with self.app.test_request_context(
            "/socket.io/",
            environ_overrides={"HTTP_UPGRADE": "websocket", "werkzeug.socket": object()},
        ), patch.object(Flask, "handle_exception", return_value="handled") as parent_handler:
            self.assertEqual(self.app.handle_exception(error), "handled")
        parent_handler.assert_called_once_with(error)


if __name__ == "__main__":
    unittest.main()
