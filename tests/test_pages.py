"""Smoke test: every page opens without an error for the roles allowed to see it.
Run:  python -m unittest tests.test_pages -v
"""
import unittest

from flask import g

from app import create_app, db
from app.models import Role, Style, StyleCategory, User
from config import TestConfig
from seed import seed

ADMIN = ["/admin/dashboard", "/admin/profile", "/admin/employees", "/admin/employees/new", "/admin/employees/1",
         "/admin/styles", "/admin/styles/new", "/admin/styles/1/edit",
         "/admin/audit/", "/admin/audit/?action=CREATE&entity=Order", "/customers/", "/customers/?q=ali",
         "/customers/new", "/customers/1", "/orders/", "/orders/?status=Pending",
         "/orders/new", "/orders/new?customer_id=1", "/orders/1", "/orders/1/edit", "/orders/3",
         "/orders/change-requests", "/measurements/requests", "/measurements/requests?state=ALL", "/measurements/new/1",
         "/measurements/1", "/measurements/reference/new/1", "/measurements/reference/1", "/notifications"]
STAFF = ["/employee/dashboard", "/employee/profile", "/customers/", "/customers/1", "/customers/new", "/orders/", "/orders/new",
         "/orders/new?customer_id=2", "/orders/1", "/measurements/requests", "/measurements/new/2",
         "/orders/change-requests", "/measurements/reference/new/2", "/notifications"]
CUSTOMER = ["/my/dashboard", "/my/profile", "/my/orders", "/my/orders/1", "/my/measurements", "/my/measurements/request",
            "/my/orders/1/change-request", "/my/gallery", "/my/gallery?category=2", "/measurements/1",
            "/measurements/reference/1", "/notifications"]


class PageTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestConfig)
        self.ctx = self.app.app_context()
        self.ctx.push()
        self.app.teardown_request(lambda exc: g.pop("_login_user", None))
        db.create_all()
        seed()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()

    def check(self, user, password, urls):
        client = self.app.test_client()
        client.post("/login", data={"username": user, "password": password})
        for url in urls:
            self.assertEqual(client.get(url).status_code, 200, "%s as %s" % (url, user))

    def test_admin_pages(self):
        self.check("admin", "admin123", ADMIN)

    def test_employee_pages(self):
        self.check("tailor1", "tailor123", STAFF)

    def test_customer_pages(self):
        self.check("cust1", "cust123", CUSTOMER)

    def test_customer_gallery_uses_motion_specific_cards(self):
        client = self.app.test_client()
        client.post("/login", data={"username": "cust1", "password": "cust123"})
        response = client.get("/my/gallery")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"gallery-card", response.data)
        self.assertIn(b"gallery-image", response.data)

    def test_seeded_style_images_load_and_child_inspiration_is_extra(self):
        client = self.app.test_client()
        client.post("/login", data={"username": "cust1", "password": "cust123"})
        styles = Style.query.order_by(Style.code).all()
        self.assertEqual(len(styles), 14)
        for style in styles:
            self.assertTrue(style.image_path, style.code)
            image = client.get("/static/" + style.image_path)
            self.assertEqual(image.status_code, 200, style.code)
            self.assertEqual(image.mimetype, "image/png", style.code)
            image.close()

        children = StyleCategory.query.filter(StyleCategory.name.like("%Child%")).one()
        all_gallery = client.get("/my/gallery").get_data(as_text=True)
        children_gallery = client.get("/my/gallery?category=%d" % children.id).get_data(as_text=True)
        self.assertIn("children-embroidered-suit-inspiration.png", all_gallery)
        self.assertIn("children-embroidered-suit-inspiration.png", children_gallery)

        admin = self.app.test_client()
        admin.post("/login", data={"username": "admin", "password": "admin123"})
        admin_gallery = admin.get("/admin/styles").get_data(as_text=True)
        self.assertIn("sty-0014-patiala-shalwar.png", admin_gallery)

    def test_role_sidebar_profile_and_theme_control(self):
        for username, password, profile_path in (
            ("admin", "admin123", "/admin/profile"),
            ("tailor1", "tailor123", "/employee/profile"),
            ("cust1", "cust123", "/my/profile"),
        ):
            client = self.app.test_client()
            client.post("/login", data={"username": username, "password": password})
            response = client.get("/")
            self.assertEqual(response.status_code, 302)
            dashboard = client.get(response.location)
            self.assertEqual(dashboard.status_code, 200)
            html = dashboard.get_data(as_text=True)
            self.assertIn('data-theme-toggle', html)
            self.assertIn('href="%s"' % profile_path, html)
            self.assertIn('data-theme-icon', html)

    def test_public_home_sections_and_login_modal(self):
        client = self.app.test_client()
        response = client.get("/")
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)
        for section in ("id=\"home\"", "id=\"services\"", "id=\"about\"", "id=\"contact\""):
            self.assertIn(section, html)
        for anchor in ('href="#services"', 'href="#about"', 'href="#contact"'):
            self.assertIn(anchor, html)
        self.assertIn('data-bs-target="#loginModal"', html)
        self.assertIn('action="/login"', html)
        self.assertIn("tel:03166166666", html)
        image = client.get("/static/images/tailoring-workshop.svg")
        self.assertEqual(image.status_code, 200)
        self.assertIn(b"<svg", image.data)
        image.close()

        login = client.post("/login", data={
            "username": "admin",
            "password": "admin123",
            "remember": "on",
        }, follow_redirects=True)
        self.assertEqual(login.status_code, 200)
        self.assertIn(b"Total orders", login.data)

    def test_login_route_and_logout_return_to_public_home(self):
        client = self.app.test_client()
        login_page = client.get("/login")
        self.assertEqual(login_page.status_code, 302)
        self.assertIn("/?login=1", login_page.location)
        home_with_login = client.get(login_page.location)
        self.assertEqual(home_with_login.status_code, 200)
        self.assertIn(b"Sign in to your account", home_with_login.data)
        self.assertIn(b"bootstrap.Modal.getOrCreateInstance(modal).show()", home_with_login.data)

        client.post("/login", data={"username": "admin", "password": "admin123"})
        logout = client.post("/logout")
        self.assertEqual(logout.status_code, 302)
        self.assertTrue(logout.location.endswith("/"))
        logged_out_home = client.get(logout.location)
        self.assertEqual(logged_out_home.status_code, 200)
        self.assertIn(b"You have been logged out.", logged_out_home.data)
        self.assertIn(b'data-bs-target="#loginModal"', logged_out_home.data)

    def test_registration_opens_and_returns_to_homepage_modal(self):
        client = self.app.test_client()
        registration_page = client.get("/register")
        self.assertEqual(registration_page.status_code, 302)
        self.assertIn("/?register=1", registration_page.location)
        home = client.get(registration_page.location)
        self.assertEqual(home.status_code, 200)
        self.assertIn(b'id="registerModal"', home.data)
        self.assertIn(b'modal-dialog-centered modal-dialog-scrollable', home.data)
        self.assertIn(b'class="modal-content"', home.data)
        self.assertIn(b'bootstrap.Modal.getOrCreateInstance(modal).show()', home.data)

        invalid_registration = client.post("/register", data={
            "account_type": "customer",
            "full_name": "A",
            "email": "invalid",
            "username": "x",
            "phone": "1",
            "password": "short",
            "confirm_password": "different",
        })
        self.assertEqual(invalid_registration.status_code, 302)
        self.assertIn("/?register=1", invalid_registration.location)
        home_with_errors = client.get(invalid_registration.location)
        self.assertEqual(home_with_errors.status_code, 200)
        self.assertIn(b"Full name must have at least 3 characters.", home_with_errors.data)
        self.assertIn(b'value="A"', home_with_errors.data)

    def test_initial_admin_setup_is_one_time_and_available_from_home(self):
        admin_role = Role.query.filter_by(name="admin").one()
        seeded_admin = User.query.filter_by(role_id=admin_role.id, is_deleted=False).one()
        client = self.app.test_client()
        self.assertNotIn(b"Shop administrator (one-time setup)", client.get("/").data)

        seeded_admin.is_deleted = True
        db.session.commit()

        home = client.get("/")
        self.assertIn(b"Shop administrator (one-time setup)", home.data)

        created = client.post("/register", data={
            "account_type": "admin",
            "full_name": "First Shop Owner",
            "email": "owner@example.test",
            "username": "firstowner",
            "password": "securepass123",
            "confirm_password": "securepass123",
        }, follow_redirects=True)
        self.assertIn(b"Your shop administrator account is ready. Please sign in to continue.", created.data)
        self.assertIn(b"Sign in to your account", created.data)
        created_user = User.query.filter_by(username="firstowner").one()
        self.assertEqual(created_user.role_name, "admin")
        self.assertTrue(created_user.is_active)

        self.assertNotIn(b"Shop administrator (one-time setup)", client.get("/").data)
        second = client.post("/register", data={
            "account_type": "admin",
            "full_name": "Second Shop Owner",
            "email": "secondowner@example.test",
            "username": "secondowner",
            "password": "securepass456",
            "confirm_password": "securepass456",
        }, follow_redirects=True)
        self.assertIn(b"initial admin account has already been created", second.data)
        self.assertIsNone(User.query.filter_by(username="secondowner").first())

if __name__ == "__main__":
    unittest.main()
