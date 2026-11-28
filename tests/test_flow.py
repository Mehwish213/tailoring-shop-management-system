"""Acceptance tests for the 18 scenarios in the project brief.

Run from the project folder:   python -m unittest tests.test_flow -v
Uses a throw-away in-memory database, so your real data is never touched.
"""
import io
import re
import shutil
import unittest
from datetime import date, timedelta

from app import create_app, db
from app.models import (AuditLog, Customer, Employee, Measurement, MeasurementRequest, Notification, Order,
                        OrderStatus, OrderStatusHistory, ReferenceSuit, Fabric, FabricImage, Style, User)
from config import TestConfig
from seed import seed
from app.utils.helpers import parse_measurements
from app.utils.uploads import UploadError, save_image

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64
FUTURE = (date.today() + timedelta(days=7)).isoformat()


def login(client, username, password):
    return client.post("/login", data={"username": username, "password": password}, follow_redirects=True)


class FlowTests(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestConfig)
        self.ctx = self.app.app_context()
        self.ctx.push()

        @self.app.teardown_request
        def forget_user(_exc):          # tests share ONE app context; real requests do not
            from flask import g
            g.pop("_login_user", None)

        db.create_all()
        seed()
        self.client = self.app.test_client()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.ctx.pop()
        shutil.rmtree(self.app.config["UPLOAD_FOLDER"], ignore_errors=True)

    # helper: fresh client logged in as someone
    def as_user(self, username, password):
        c = self.app.test_client()
        r = login(c, username, password)
        self.assertEqual(r.status_code, 200)
        return c

    def test_01_admin_login_and_dashboard(self):
        c = self.as_user("admin", "admin123")
        r = c.get("/admin/dashboard")
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"Total orders", r.data)

    def test_02_wrong_password_rejected(self):
        r = login(self.app.test_client(), "admin", "nope")
        self.assertIn(b"Invalid username or password", r.data)

    def test_login_next_cannot_redirect_to_another_role_dashboard(self):
        response = self.app.test_client().post(
            "/login?next=/admin/dashboard",
            data={"username": "cust1", "password": "cust123"},
            follow_redirects=True,
        )
        self.assertIn(b"My profile", response.data)
        self.assertNotIn(b"Total orders", response.data)

    def test_03_admin_registers_employee(self):
        c = self.as_user("admin", "admin123")
        r = c.post("/admin/employees/new", data=dict(full_name="Sara Tailor", phone="03456789012", address="Lahore",
                                                      designation_id=2, username="sara", password="secret12"),
                   follow_redirects=True)
        self.assertIn(b"Employee EMP-0003 created", r.data)
        emp = Employee.query.filter_by(employee_code="EMP-0003").one()
        self.assertTrue(emp.user.check_password("secret12"))
        self.assertNotEqual(emp.user.password_hash, "secret12")          # stored hashed
        self.as_user("sara", "secret12")                                  # can log in
        # deactivate -> cannot log in
        c.post("/admin/employees/%d/toggle" % emp.id)
        r = login(self.app.test_client(), "sara", "secret12")
        self.assertIn(b"Invalid username or password", r.data)

    def test_04_to_14_full_workflow(self):
        emp = self.as_user("tailor1", "tailor123")
        # 3. employee registers a customer
        r = emp.post("/customers/new", data=dict(full_name="Zain Malik", phone="03999999999", address="Gulberg",
                                                  category_id=1), follow_redirects=True)
        self.assertIn(b"Zain Malik", r.data)
        zain = Customer.query.filter_by(phone="03999999999").one()
        # duplicate phone rejected
        r = emp.post("/customers/new", data=dict(full_name="Other Person", phone="03999999999", category_id=1),
                     follow_redirects=True)
        self.assertIn(b"already exists", r.data)
        self.assertEqual(Customer.query.filter_by(phone="03999999999").count(), 1)

        # 4. customized measurements (men template, fields f_<id>)
        self.assertIsNone(zain.current_measurement)
        from app.models import MeasurementTemplate
        tpl = MeasurementTemplate.query.filter_by(category_id=zain.category_id).one()
        data = {"unit_id": 1, "notes": "first time"}
        for f in tpl.fields:
            data["f_%d" % f.id] = "20.5" if f.is_required else "18.5"
        r = emp.post("/measurements/new/%d" % zain.id, data=data, follow_redirects=True)
        self.assertEqual(Measurement.query.filter_by(customer_id=zain.id).count(), 1)

        # 5. reference suit with pictures
        r = emp.post("/measurements/reference/new/%d" % zain.id, data=dict(
            title="Grey suit", garment_type_id=6, description="d", fitting_notes="n",
            images=[(io.BytesIO(PNG), "suit1.png"), (io.BytesIO(PNG), "suit2.png")]),
            content_type="multipart/form-data", follow_redirects=True)
        self.assertIn(b"Reference suit saved", r.data)
        suit = ReferenceSuit.query.filter_by(customer_id=zain.id).one()
        self.assertEqual(len(suit.images), 2)
        # fake image rejected
        r = emp.post("/measurements/reference/new/%d" % zain.id, data=dict(
            title="Bad", garment_type_id=6, images=[(io.BytesIO(b"not an image"), "x.png")]),
            content_type="multipart/form-data", follow_redirects=True)
        self.assertIn(b"valid image", r.data)

        # 6 + 7. order with garments, fabric pictures, assignment (employee -> self)
        r = emp.post("/orders/new", data=dict(
            customer_id=zain.id, expected_delivery=FUTURE, measurement_method="MEASUREMENTS",
            special_instructions="Handle with care", idx=["0", "1"],
            garment_0=1, qty_0=2, fabric_type_0="Cotton", color_0="White",
            reference_image_0=[(io.BytesIO(PNG), "reference0.png")],
            images_0=[(io.BytesIO(PNG), "f1.png")],
            garment_1=3, qty_1=1, fabric_type_1="Wool", color_1="Grey",
            reference_image_1=[(io.BytesIO(PNG), "reference1.png")]),
            content_type="multipart/form-data", follow_redirects=True)
        self.assertIn(b"created", r.data)
        order = Order.query.filter_by(customer_id=zain.id).one()
        self.assertTrue(order.order_no.startswith("TS-"))
        self.assertEqual(len(order.items), 2)
        self.assertEqual(order.assigned_employee.user.username, "tailor1")
        self.assertEqual(len(order.items[0].fabrics[0].images), 1)
        self.assertEqual(order.items[0].measurement_id, zain.current_measurement.id)
        fabric = order.items[1].fabrics[0]
        r = emp.post("/orders/%d/fabrics/%d/images" % (order.id, fabric.id), data=dict(
            images=[(io.BytesIO(PNG), "late.png")]), content_type="multipart/form-data", follow_redirects=True)
        self.assertEqual(FabricImage.query.filter_by(fabric_id=fabric.id).count(), 1)

        # give the customer a login to test the customer side: Zain's default login = phone/phone
        cust = self.as_user("03999999999", "03999999999")
        # 8. customer sees order; 18. employee contact shown
        r = cust.get("/my/dashboard")
        self.assertIn(order.order_no.encode(), r.data)
        self.assertIn(b"03001234567", r.data)                              # tailor1's phone
        r = cust.get("/my/orders/%d" % order.id)
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"Usman Tailor", r.data)
        # 9. measurement history
        self.assertEqual(cust.get("/my/measurements").status_code, 200)
        # 10. customer submits update request -> pending, approved measurement untouched
        before = Measurement.query.filter_by(customer_id=zain.id).count()
        req_data = {"unit_id": 1, "customer_note": "I lost weight",
                    "base_measurement_id": str(zain.current_measurement.id)}
        for f in tpl.fields:
            req_data["f_%d" % f.id] = "19.0" if f.is_required else ""
        wrong_unit_data = dict(req_data, unit_id=2)
        r = cust.post("/my/measurements/request", data=wrong_unit_data, follow_redirects=True)
        self.assertIn(b"must keep the selected measurement version", r.data)
        self.assertEqual(MeasurementRequest.query.filter_by(customer_id=zain.id).count(), 0)
        r = cust.post("/my/measurements/request", data=req_data, follow_redirects=True)
        self.assertIn(b"Request submitted", r.data)
        req = MeasurementRequest.query.filter_by(customer_id=zain.id).one()
        self.assertEqual(req.request_state, "PENDING_VERIFICATION")
        for field in tpl.fields:
            if not field.is_required:
                self.assertEqual(req.value_map()[field.id], 18.5)
        self.assertEqual(Measurement.query.filter_by(customer_id=zain.id).count(), before)
        # second pending request blocked
        r = cust.get("/my/measurements/request", follow_redirects=True)
        self.assertIn(b"already have a request", r.data)

        # 11 + 12. employee verifies -> NEW version, old preserved
        approve = {"action": "approve", "notes": "ok"}
        for f in tpl.fields:
            approve["f_%d" % f.id] = "19.5" if f.is_required else str(req.value_map()[f.id])
        r = emp.post("/measurements/requests/%d" % req.id, data=approve, follow_redirects=True)
        self.assertIn(b"approved", r.data)
        versions = Measurement.query.filter_by(customer_id=zain.id).order_by(Measurement.version_no).all()
        self.assertEqual([v.version_no for v in versions], [1, 2])
        self.assertFalse(versions[0].is_current)
        self.assertTrue(versions[1].is_current)
        self.assertEqual(versions[0].values[0].value, 20.5)                # old value untouched
        self.assertEqual(versions[1].values[0].value, 19.5)
        for field in tpl.fields:
            if not field.is_required:
                self.assertEqual(versions[1].value_map()[field.id], 18.5)

        # 13 + 14. employee updates status -> customer notification
        ready = db.session.execute(db.text("select id from order_statuses where name='Ready for Pickup'")).scalar()
        for status_name in ("In Progress", "Quality Check", "Ready for Pickup"):
            status_id = db.session.execute(db.text("select id from order_statuses where name=:name"),
                                           {"name": status_name}).scalar()
            r = emp.post("/orders/%d/status" % order.id, data={"status_id": status_id, "note": "stitching update"},
                         follow_redirects=True)
        self.assertIn(b"customer was notified", r.data)
        self.assertEqual(db.session.get(Order, order.id).order_status.name, "Ready for Pickup")
        notes = Notification.query.filter_by(user_id=zain.user_id).all()
        self.assertTrue(any("READY FOR PICKUP" in n.message for n in notes))
        r = cust.get("/my/dashboard")
        self.assertIn(b"READY FOR PICKUP", r.data)
        delivered_id = db.session.execute(db.text("select id from order_statuses where name='Delivered'")).scalar()
        emp.post("/orders/%d/status" % order.id, data={"status_id": delivered_id}, follow_redirects=True)
        self.assertEqual(db.session.get(Order, order.id).order_status.name, "Delivered")
        self.assertIn(b"Delivered", cust.get("/my/orders/%d" % order.id).data)

        # 15 + 16. admin sees all activity; audit has actor, old/new values
        admin = self.as_user("admin", "admin123")
        r = admin.get("/admin/audit/")
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"Usman Tailor", r.data)
        log = AuditLog.query.filter_by(action="STATUS_CHANGE", entity_type="Order", record_id=order.id).order_by(
            AuditLog.id.desc()).first()
        self.assertEqual(log.user_role, "employee")
        self.assertEqual(log.user.username, "tailor1")
        self.assertEqual(log.new["status"], "Delivered")
        self.assertEqual(log.old["status"], "Ready for Pickup")
        self.assertTrue(AuditLog.query.filter_by(action="CREATE", entity_type="Customer", record_id=zain.id).count())
        self.assertTrue(AuditLog.query.filter_by(action="CREATE", entity_type="Measurement").count() >= 2)

        # admin soft-deletes the customer: row kept, audit has DELETE by admin
        admin.post("/customers/%d/delete" % zain.id, follow_redirects=True)
        kept = db.session.get(Customer, zain.id)
        self.assertTrue(kept.is_deleted)
        dlog = AuditLog.query.filter_by(action="DELETE", entity_type="Customer", record_id=zain.id).one()
        self.assertEqual(dlog.user.username, "admin")
        self.assertEqual(kept.deleted_by, dlog.user_id)
        # deleted customer can no longer log in
        r = login(self.app.test_client(), "03999999999", "03999999999")
        self.assertIn(b"Invalid username or password", r.data)

    def test_17_access_control(self):
        anon = self.app.test_client()
        self.assertEqual(anon.get("/admin/dashboard").status_code, 302)    # redirected to login
        emp = self.as_user("tailor1", "tailor123")
        cust = self.as_user("cust1", "cust123")
        admin = self.as_user("admin", "admin123")
        for url in ("/admin/dashboard", "/admin/audit/", "/admin/employees", "/admin/styles"):
            self.assertEqual(emp.get(url).status_code, 403, url)
            self.assertEqual(cust.get(url).status_code, 403, url)
        for url in ("/employee/dashboard", "/customers/", "/orders/", "/measurements/requests"):
            self.assertEqual(cust.get(url).status_code, 403, url)
        self.assertEqual(admin.get("/employee/dashboard").status_code, 403)
        self.assertEqual(emp.get("/my/dashboard").status_code, 403)
        # employee cannot delete / edit sensitive info / assign
        self.assertEqual(emp.post("/customers/1/delete").status_code, 403)
        self.assertEqual(emp.get("/customers/1/edit").status_code, 403)
        self.assertEqual(emp.post("/orders/1/assign", data={"employee_id": 2}).status_code, 403)
        # employee 1 cannot open or update employee 2's order (order 3 belongs to tailor2)
        order3 = db.session.get(Order, 3)
        self.assertEqual(order3.assigned_employee.user.username, "tailor2")
        self.assertEqual(emp.get("/orders/3").status_code, 403)
        self.assertEqual(emp.post("/orders/3/status", data={"status_id": 3}).status_code, 403)
        order1 = db.session.get(Order, 1)
        order1.created_by = User.query.filter_by(username="tailor1").one().id
        order1.assigned_employee_id = Employee.query.filter(
            Employee.user_id == User.query.filter_by(username="tailor2").one().id).one().id
        db.session.commit()
        self.assertEqual(emp.get("/orders/1").status_code, 403)
        self.assertNotIn(order1.order_no.encode(), emp.get("/orders/").data)
        # customer cannot see someone else's order (order 2 belongs to cust2)
        self.assertEqual(cust.get("/my/orders/2").status_code, 404)
        self.assertEqual(cust.get("/my/orders/1").status_code, 200)
        # customer cannot open another customer's measurement
        other = Measurement.query.filter_by(customer_id=2).first()
        self.assertEqual(cust.get("/measurements/%d" % other.id).status_code, 403)

    def test_invalid_measurements_and_malformed_ids_are_rejected(self):
        from app.models import MeasurementTemplate

        template = MeasurementTemplate.query.filter_by(category_id=1).one()
        field = next(field for field in template.fields if field.is_required)
        values, errors = parse_measurements({"f_%d" % field.id: "nan"}, [field])
        self.assertEqual(values, {})
        self.assertTrue(errors)

        employee = self.as_user("tailor1", "tailor123")
        before = Measurement.query.filter_by(customer_id=1).count()
        data = {"unit_id": "not-an-id"}
        for item in template.fields:
            data["f_%d" % item.id] = "20" if item.is_required else ""
        response = employee.post("/measurements/new/1", data=data)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(Measurement.query.filter_by(customer_id=1).count(), before)

        status_before = db.session.get(Order, 1).status_id
        response = employee.post("/orders/1/status", data={"status_id": "not-an-id"})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(db.session.get(Order, 1).status_id, status_before)

        admin = self.as_user("admin", "admin123")
        response = admin.post("/customers/new", data={
            "full_name": "Test Customer", "phone": "03999999998", "category_id": "not-an-id",
        })
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(Customer.query.filter_by(phone="03999999998").first())
        before_orders = Order.query.count()
        for employee_id in ("not-an-id", "999"):
            response = admin.post("/orders/new", data={
                "customer_id": 1, "employee_id": employee_id, "expected_delivery": FUTURE,
                "measurement_method": "MEASUREMENTS", "idx": ["0"], "garment_0": 1, "qty_0": 1,
            })
            self.assertEqual(response.status_code, 200)
            self.assertIn(b"Select an active employee", response.data)
            self.assertEqual(Order.query.count(), before_orders)

    def test_webp_upload_requires_webp_signature(self):
        from werkzeug.datastructures import FileStorage

        invalid_webp = FileStorage(stream=io.BytesIO(b"RIFF0000NOPE"), filename="invalid.webp")
        with self.assertRaises(UploadError):
            save_image(invalid_webp, "reference")

    def test_csrf_rejects_missing_token(self):
        self.app.config["WTF_CSRF_ENABLED"] = True
        client = self.app.test_client()
        login_page = client.get("/login", follow_redirects=True)
        token = re.search(rb'name="csrf_token" value="([^"]+)"', login_page.data).group(1).decode()
        response = client.post("/login", data={
            "username": "admin", "password": "admin123", "csrf_token": token,
        })
        self.assertEqual(response.status_code, 302)
        response = client.post("/customers/new", data={
            "full_name": "Test Customer", "phone": "03999999998", "category_id": 1,
        })
        self.assertEqual(response.status_code, 400)

    def test_production_requires_secret_and_secure_cookies(self):
        class WeakProductionConfig(TestConfig):
            APP_ENV = "production"
            SECRET_KEY = "too-short"

        with self.assertRaisesRegex(RuntimeError, "at least 32 characters"):
            create_app(WeakProductionConfig)

        class MissingSecretProductionConfig(TestConfig):
            APP_ENV = "production"
            SECRET_KEY = None

        with self.assertRaisesRegex(RuntimeError, "at least 32 characters"):
            create_app(MissingSecretProductionConfig)

        class ProductionTestConfig(TestConfig):
            APP_ENV = "production"
            SECRET_KEY = "qa-only-test-secret-key-that-is-at-least-32-chars"
            SESSION_COOKIE_SECURE = False
            REMEMBER_COOKIE_SECURE = False

        app = create_app(ProductionTestConfig)
        self.assertTrue(app.config["SESSION_COOKIE_SECURE"])
        self.assertTrue(app.config["REMEMBER_COOKIE_SECURE"])
        self.assertFalse(app.debug)
        with app.app_context():
            seed()
        response = app.test_client().post("/login", data={
            "username": "admin", "password": "admin123",
        }, base_url="https://example.test")
        session_cookie = response.headers["Set-Cookie"]
        self.assertIn("Secure", session_cookie)
        self.assertIn("HttpOnly", session_cookie)
        self.assertIn("SameSite=Lax", session_cookie)

    def test_complete_order_status_transition_matrix(self):
        from app.routes.orders import STATUS_TRANSITIONS

        statuses = {status.name: status for status in OrderStatus.query.all()}
        all_names = set(statuses)
        expected = {
            "Pending": {"Assigned", "On Hold"},
            "Assigned": {"In Progress", "On Hold"},
            "In Progress": {"Quality Check", "On Hold"},
            "Quality Check": {"In Progress", "Ready for Pickup", "On Hold"},
            "Ready for Pickup": {"Delivered", "On Hold"},
            "On Hold": {"In Progress"},
            "Delivered": set(),
        }
        self.assertEqual(all_names, set(expected))
        self.assertEqual(STATUS_TRANSITIONS, {key: value for key, value in expected.items()
                                               if key != "On Hold"})

        order = db.session.get(Order, 1)
        employee = self.as_user("tailor1", "tailor123")
        admin = self.as_user("admin", "admin123")
        order.assigned_employee_id = Employee.query.join(User).filter(User.username == "tailor1").one().id
        db.session.commit()

        for actor in (admin, employee):
            for source_name in sorted(all_names):
                for target_name in sorted(all_names):
                    source, target = statuses[source_name], statuses[target_name]
                    OrderStatusHistory.query.filter_by(order_id=order.id).delete()
                    order.status_id = source.id
                    if source_name == "On Hold":
                        db.session.add(OrderStatusHistory(
                            order_id=order.id, old_status_id=statuses["In Progress"].id,
                            new_status_id=source.id, changed_by=1, note="Matrix setup",
                        ))
                    db.session.commit()

                    page = actor.get("/orders/%d" % order.id)
                    self.assertEqual(page.status_code, 200)
                    menu = re.search(rb'<select class="form-select mb-2" name="status_id"[^>]*>(.*?)</select>',
                                     page.data, re.DOTALL)
                    if expected[source_name]:
                        self.assertIsNotNone(menu, "%s should offer next statuses" % source_name)
                        offered = {
                            name.decode() for name in re.findall(rb"<option value=\"\d+\">([^<]+)</option>",
                                                                 menu.group(1))
                        }
                    else:
                        self.assertIsNone(menu, "%s should have no status form" % source_name)
                        self.assertIn(b"Delivered orders are closed", page.data)
                        offered = set()
                    self.assertEqual(offered, expected[source_name])

                    response = actor.post("/orders/%d/status" % order.id, data={"status_id": target.id})
                    self.assertEqual(response.status_code, 302)
                    resulting = db.session.get(Order, order.id).order_status.name
                    if target_name in expected[source_name]:
                        self.assertEqual(resulting, target_name, "%s -> %s" % (source_name, target_name))
                    else:
                        self.assertEqual(resulting, source_name, "%s -> %s must be rejected" %
                                         (source_name, target_name))

            for resume_name in sorted(all_names - {"On Hold", "Delivered"}):
                hold = statuses["On Hold"]
                resume = statuses[resume_name]
                OrderStatusHistory.query.filter_by(order_id=order.id).delete()
                order.status_id = hold.id
                db.session.add(OrderStatusHistory(
                    order_id=order.id, old_status_id=resume.id, new_status_id=hold.id,
                    changed_by=1, note="Matrix hold setup",
                ))
                db.session.commit()
                page = actor.get("/orders/%d" % order.id)
                self.assertIn(('<option value="%d">%s</option>' % (resume.id, resume.name)).encode(), page.data)
                self.assertEqual(len(re.findall(rb"<option value=\"\d+\">([^<]+)</option>", page.data)), 1)
                response = actor.post("/orders/%d/status" % order.id, data={"status_id": resume.id})
                self.assertEqual(response.status_code, 302)
                self.assertEqual(db.session.get(Order, order.id).order_status.name, resume_name)

        customer = self.as_user("cust1", "cust123")
        order.status_id = statuses["Pending"].id
        db.session.commit()
        self.assertEqual(customer.post("/orders/%d/status" % order.id,
                                       data={"status_id": statuses["Assigned"].id}).status_code, 403)

        other_employee = self.as_user("tailor2", "tailor123")
        self.assertEqual(other_employee.post("/orders/%d/status" % order.id,
                                             data={"status_id": statuses["Assigned"].id}).status_code, 403)

    def test_19_audit_columns_everywhere(self):
        for table in db.metadata.sorted_tables:
            cols = set(table.columns.keys())
            for needed in ("id", "created_at", "updated_at", "created_by", "updated_by", "status",
                           "is_deleted", "deleted_by"):
                self.assertIn(needed, cols, "%s misses %s" % (table.name, needed))

    def test_20_foreign_keys_enforced(self):
        from sqlalchemy.exc import IntegrityError
        db.session.add(Order(order_no="X", customer_id=9999, expected_delivery=date.today(),
                             measurement_method="MEASUREMENTS", status_id=1))
        with self.assertRaises(IntegrityError):
            db.session.commit()
        db.session.rollback()

    def test_21_admin_order_assign_and_notifications(self):
        admin = self.as_user("admin", "admin123")
        # order 4 (cust3) is Pending and unassigned
        r = admin.post("/orders/4/assign", data={"employee_id": 1}, follow_redirects=True)
        self.assertIn(b"assigned to Usman Tailor", r.data)
        o = db.session.get(Order, 4)
        self.assertEqual(o.order_status.name, "Assigned")
        self.assertEqual(Notification.query.filter_by(user_id=o.assigned_employee.user_id).count() >= 1, True)
        log = AuditLog.query.filter_by(entity_type="Order", record_id=4, action="UPDATE").one()
        self.assertEqual(log.new["assigned_employee"], "Usman Tailor")

    def test_22_style_gallery(self):
        admin = self.as_user("admin", "admin123")
        r = admin.post("/admin/styles/new", data=dict(name="Test Style", category_id=1, description="x",
                                                      image=(io.BytesIO(PNG), "s.png")),
                       content_type="multipart/form-data", follow_redirects=True)
        self.assertIn(b"added", r.data)
        cust = self.as_user("cust1", "cust123")
        r = cust.get("/my/gallery")
        self.assertIn(b"Test Style", r.data)
        self.assertIn(b"15 designs", r.data)
        self.assertIn(b"page=2", cust.get("/my/gallery?page=2").data)
        women = cust.get("/my/gallery?category=2")
        self.assertIn(b"Women&#39;s Designs", women.data)
        self.assertIn(b"Embroidered Front Kameez", women.data)
        self.assertNotIn(b"Classic Collar Shirt", women.data)
        children = cust.get("/my/gallery?category=3")
        self.assertIn(b"Children&#39;s Designs", children.data)
        self.assertIn(b"Kids Waistcoat Set", children.data)
        for image in ("mens-kurta.svg", "womens-kameez.svg", "children-waistcoat.svg"):
            response = cust.get("/static/images/designs/" + image)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.mimetype, "image/svg+xml")
            response.close()
        broken_style = Style.query.filter_by(code="STY-0004").one()
        broken_style.image_path = "uploads/qa-missing-image.webp"
        db.session.commit()
        women = cust.get("/my/gallery?category=2")
        self.assertIn(b'data-image-fallback-src="/static/images/designs/womens-kameez.svg"', women.data)
        self.assertEqual(cust.get("/static/uploads/qa-missing-image.webp").status_code, 404)
        fallback_image = cust.get("/static/images/designs/womens-kameez.svg")
        self.assertEqual(fallback_image.status_code, 200)
        fallback_image.close()
        from app.models import Customer
        cust1 = Customer.query.filter_by(customer_code="CUS-0001").one()
        r = cust.post("/my/gallery/1/request", data=dict(
            request_type="NEW", garment_type_id=1,
            measurement_id=cust1.current_measurement.id,
            reference_image=(io.BytesIO(PNG), "style-reference.png"),
            fabric_type="Cotton", fabric_color="Blue", fabric_quantity="3 m",
            fabric_notes="Soft fabric", note="Keep it traditional"),
            content_type="multipart/form-data", follow_redirects=True)
        self.assertIn(b"submitted for Admin review", r.data)

    def test_customer_registration_and_employee_approval(self):
        registration = self.app.test_client()
        response = registration.post("/register", data={
            "account_type": "customer", "full_name": "New Customer", "email": "new@example.com",
            "username": "newcustomer", "phone": "03445556677", "category_id": 1,
            "password": "securepass123", "confirm_password": "securepass123",
        }, follow_redirects=True)
        self.assertIn(b"customer account is ready", response.data)
        self.assertEqual(response.request.path, "/")
        self.assertIn(b'id="registerModal"', response.data)
        user = User.query.filter_by(username="newcustomer").one()
        self.assertEqual(user.email, "new@example.com")
        self.assertNotEqual(user.password_hash, "securepass123")
        self.assertEqual(login(self.app.test_client(), "new@example.com", "securepass123").status_code, 200)

        response = registration.post("/register", data={
            "account_type": "employee", "full_name": "New Tailor", "email": "tailor@example.com",
            "username": "newtailor", "phone": "03445556678",
            "password": "securepass123", "confirm_password": "securepass123",
        }, follow_redirects=True)
        self.assertIn(b"must approve", response.data)
        self.assertEqual(response.request.path, "/")
        employee = Employee.query.join(User).filter(User.username == "newtailor").one()
        self.assertFalse(employee.user.is_enabled)
        self.assertIn(b"Invalid username or password",
                      login(self.app.test_client(), "newtailor", "securepass123").data)
        admin = self.as_user("admin", "admin123")
        admin.post("/admin/employees/%d/toggle" % employee.id)
        self.assertEqual(login(self.app.test_client(), "newtailor", "securepass123").status_code, 200)

    def test_notification_read_state_is_persisted_and_private(self):
        user = User.query.filter_by(username="cust1").one()
        notification = Notification(user_id=user.id, title="Test", message="Read me",
                                    link="/my/dashboard")
        db.session.add(notification)
        db.session.commit()
        customer = self.as_user("cust1", "cust123")
        response = customer.get("/notifications/%d/open" % notification.id)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(db.session.get(Notification, notification.id).is_read)
        customer.get("/notifications/%d/open" % notification.id)
        self.assertTrue(db.session.get(Notification, notification.id).is_read)
        other = self.as_user("cust2", "cust123")
        self.assertEqual(other.get("/notifications/%d/open" % notification.id).status_code, 404)

    def test_order_change_request_only_applies_after_approval(self):
        order = db.session.get(Order, 1)
        customer = self.as_user("cust1", "cust123")
        response = customer.post("/my/orders/%d/change-request" % order.id, data={
            "reason": "Please update the fitting note.",
            "change_fields": ["special_instructions", "garment_type", "style", "fabric_type", "color",
                              "fabric_quantity", "fabric_notes"],
            "special_instructions": "Please allow extra room at the cuff.",
            "item_id": order.items[0].id,
            "garment_type_id": 7,
            "style_id": 1,
            "fabric_type": "Linen",
            "color": "Black",
            "fabric_quantity": "4 meters",
            "fabric_notes": "Pre-washed",
        }, follow_redirects=True)
        self.assertIn(b"submitted for staff review", response.data)
        change = order.change_requests[0]
        self.assertEqual(order.special_instructions, "Demo order")
        employee = self.as_user("tailor1", "tailor123")
        self.assertEqual(employee.get("/orders/change-requests/%d" % change.id).status_code, 200)
        response = employee.post("/orders/change-requests/%d" % change.id,
                                 data={"action": "approve", "review_note": "Reviewed against progress."},
                                 follow_redirects=True)
        self.assertIn(b"Change request approved", response.data)
        self.assertEqual(order.special_instructions, "Please allow extra room at the cuff.")
        self.assertEqual(order.items[0].garment_type.name, "Kurta")
        self.assertEqual(order.items[0].style.name, "Classic Collar Shirt")
        self.assertEqual(order.items[0].fabrics[0].fabric_type, "Linen")
        self.assertEqual(order.items[0].fabrics[0].quantity_text, "4 meters")
        self.assertEqual(order.items[0].fabrics[0].notes, "Pre-washed")
        self.assertEqual(change.request_state, "APPROVED")

    def test_delivered_order_change_cannot_be_approved(self):
        order = db.session.get(Order, 1)
        customer = self.as_user("cust1", "cust123")
        customer.post("/my/orders/%d/change-request" % order.id, data={
            "reason": "A late request.", "change_fields": ["special_instructions"],
            "special_instructions": "Change after delivery.",
        })
        change = order.change_requests[0]
        from app.utils.helpers import get_status
        order.status_id = get_status("Delivered").id
        db.session.commit()
        employee = self.as_user("tailor1", "tailor123")
        response = employee.post("/orders/change-requests/%d" % change.id,
                                 data={"action": "approve"}, follow_redirects=True)
        self.assertIn(b"Delivered orders cannot receive normal change approvals", response.data)
        self.assertEqual(order.special_instructions, "Demo order")
        self.assertEqual(change.request_state, "PENDING_REVIEW")

    def test_measurement_deletion_rejected_when_active_order_uses_version(self):
        measurement = Measurement.query.filter_by(customer_id=1, version_no=1).one()
        customer = self.as_user("cust1", "cust123")
        response = customer.post("/my/measurements/%d/delete-request" % measurement.id,
                                 follow_redirects=True)
        self.assertIn(b"Deletion request submitted", response.data)
        deletion = MeasurementRequest.query.filter_by(request_type="DELETE").one()
        admin = self.as_user("admin", "admin123")
        self.assertEqual(admin.get("/measurements/requests/%d" % deletion.id).status_code, 200)
        response = admin.post("/measurements/requests/%d" % deletion.id,
                              data={"action": "approve"}, follow_redirects=True)
        self.assertIn(b"used by active order", response.data)
        self.assertFalse(measurement.is_deleted)

    def test_customer_new_measurement_form_is_empty_and_update_is_prefilled(self):
        measurement = Measurement.query.filter_by(customer_id=1, version_no=1).one()
        customer = self.as_user("cust1", "cust123")
        fresh = customer.get("/my/measurements/request")
        self.assertEqual(fresh.status_code, 200)
        self.assertNotIn(b'value="18.0"', fresh.data)
        update = customer.get("/my/measurements/request?measurement_id=%d" % measurement.id)
        self.assertEqual(update.status_code, 200)
        self.assertIn(b'value="18.0"', update.data)

    def test_admin_can_approve_new_measurement_without_resubmitting_every_field(self):
        customer = self.as_user("cust1", "cust123")
        from app.models import MeasurementTemplate
        template = MeasurementTemplate.query.filter_by(category_id=1).one()
        data = {"unit_id": "1", "customer_note": "Please verify"}
        for field in template.fields:
            data["f_%d" % field.id] = "21.5"
        response = customer.post("/my/measurements/request", data=data, follow_redirects=True)
        self.assertIn(b"Request submitted", response.data)
        req = MeasurementRequest.query.filter_by(customer_id=1, request_state="PENDING_VERIFICATION").first()
        admin = self.as_user("admin", "admin123")
        response = admin.post("/measurements/requests/%d" % req.id,
                              data={"action": "approve", "notes": "Verified"},
                              follow_redirects=True)
        self.assertNotIn(b"Bad Request", response.data)
        self.assertIn(b"approved", response.data.lower())
        self.assertEqual(db.session.get(MeasurementRequest, req.id).request_state, "APPROVED")
        self.assertTrue(Notification.query.filter_by(
            user_id=req.customer.user_id,
            title="Measurement request approved",
        ).count() >= 1)

    def test_customer_can_change_category_profile_without_verification(self):
        customer = self.as_user("cust1", "cust123")
        response = customer.post("/my/profile", data={
            "full_name": "Ali Raza",
            "email": "cust1@example.com",
            "phone": "03111111111",
            "category_id": "2",
            "address": "Model Town",
            "password": "",
        }, follow_redirects=True)
        self.assertIn(b"Profile updated", response.data)
        self.assertEqual(Customer.query.filter_by(customer_code="CUS-0001").one().category_id, 2)

    def test_audit_date_filters_and_server_side_page_metadata(self):
        admin = self.as_user("admin", "admin123")
        response = admin.get("/admin/audit/?action=CREATE&page=2")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"records", response.data)
        self.assertIn(b"Previous", response.data)
        today = date.today().isoformat()
        filtered = admin.get("/admin/audit/?date_from=%s&date_to=%s" % (today, today))
        self.assertEqual(filtered.status_code, 200)


if __name__ == "__main__":
    unittest.main()
