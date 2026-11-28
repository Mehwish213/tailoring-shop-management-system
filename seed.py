"""Creates all tables and fills demo data.

    python seed.py            -> create tables + demo data (only if empty)
    python seed.py --reset    -> DELETE everything and start again
"""
import sys
from datetime import date, timedelta

from app import create_app, db
from app.models import (Customer, CustomerCategory, Designation, Employee, Fabric, GarmentType, Measurement,
                        MeasurementField, MeasurementTemplate, MeasurementUnit, MeasurementValue, Order,
                        OrderAssignment, OrderItem, OrderStatus, OrderStatusHistory, ReferenceSuit, Role,
                        Style, StyleCategory, User, Notification)
from app.utils.audit import log_action

MEN = [("Shoulder", 1), ("Chest", 1), ("Waist", 1), ("Hip", 0), ("Neck / Collar", 1), ("Sleeve Length", 1),
       ("Sleeve Width", 0), ("Shirt Length", 1), ("Trouser Length", 1), ("Thigh", 0), ("Knee", 0),
       ("Bottom Width", 0)]
WOMEN = [("Shoulder", 1), ("Chest / Bust", 1), ("Waist", 1), ("Hip", 1), ("Armhole", 0), ("Sleeve Length", 1),
         ("Sleeve Width", 0), ("Shirt Length", 1), ("Neck Width", 0), ("Front Neck Depth", 0),
         ("Back Neck Depth", 0), ("Daman Width", 0), ("Trouser Length", 1), ("Shalwar Length", 0)]
CHILD = [("Shoulder", 1), ("Chest", 1), ("Waist", 0), ("Sleeve Length", 1), ("Shirt Length", 1),
         ("Trouser Length", 0), ("Neck", 0)]
STATUSES = [("Pending", "secondary"), ("Assigned", "info"), ("In Progress", "primary"), ("Quality Check", "warning"),
            ("Ready for Pickup", "success"), ("Delivered", "dark"), ("On Hold", "danger")]
STYLE_CATS = ["Men's Designs", "Women's Designs", "Children's Designs", "Shirt Designs", "Neck Designs",
              "Sleeve Designs", "Shalwar and Trouser Designs"]
STYLES = [("Classic Collar Shirt", 4, "Standard collar, button placket."), ("Band Collar Kurta", 1, "Mandarin collar kurta."),
          ("Sherwani Cut", 1, "Formal long coat with fitted waist."), ("Embroidered Front Kameez", 2, "Hand-embroidered neckline."),
          ("A-Line Frock", 2, "Flared daman, knee length."), ("Kids Waistcoat Set", 3, "Waistcoat with matching trouser."),
          ("Round Neck", 5, "Simple round neckline."), ("V Neck", 5, "Deep V neckline."), ("Boat Neck", 5, "Wide shallow neckline."),
          ("Full Sleeve", 6, "Straight full sleeve with cuff."), ("Bell Sleeve", 6, "Flared bell sleeve."),
          ("Cap Sleeve", 6, "Short cap sleeve."), ("Straight Trouser", 7, "Straight cut trouser."),
          ("Patiala Shalwar", 7, "Gathered Patiala shalwar.")]


def add_user(username, password, full_name, role):
    user = User(username=username, full_name=full_name, role_id=Role.query.filter_by(name=role).one().id)
    user.set_password(password)
    db.session.add(user)
    db.session.flush()
    return user


def add_measurement(customer, template, values, unit, notes=""):
    m = Measurement(customer_id=customer.id, template_id=template.id, unit_id=unit.id, version_no=1,
                    is_current=True, measured_on=date.today() - timedelta(days=20), notes=notes, source="STAFF")
    db.session.add(m)
    db.session.flush()
    for field, number in zip(template.fields, values):
        db.session.add(MeasurementValue(measurement_id=m.id, field_id=field.id, value=number))
    log_action("CREATE", "Measurement", m.id, new={"customer_id": customer.id, "version_no": 1})
    return m


def add_order(customer, employee, garment, status, days_left, method="MEASUREMENTS", suit=None, fabric=("Cotton", "White")):
    order = Order(order_no="TMP", customer_id=customer.id, expected_delivery=date.today() + timedelta(days=days_left),
                  measurement_method=method, status_id=OrderStatus.query.filter_by(name=status).one().id,
                  assigned_employee_id=employee.id if employee else None,
                  special_instructions="Demo order", order_date=date.today() - timedelta(days=3))
    db.session.add(order)
    db.session.flush()
    order.order_no = "TS-%d-%04d" % (date.today().year, order.id)
    garment_row = GarmentType.query.filter_by(name=garment).one()
    item = OrderItem(order_id=order.id, garment_type_id=garment_row.id, quantity=2,
                     measurement_id=customer.current_measurement.id if method == "MEASUREMENTS" else None,
                     reference_suit_id=suit.id if suit else None)
    db.session.add(item)
    db.session.flush()
    db.session.add(Fabric(order_item_id=item.id, fabric_type=fabric[0], color=fabric[1], quantity_text="5 m"))
    db.session.add(OrderStatusHistory(order_id=order.id, new_status_id=order.status_id, note="Seed data"))
    if employee:
        db.session.add(OrderAssignment(order_id=order.id, employee_id=employee.id, is_current=True))
    log_action("CREATE", "Order", order.id, new={"order_no": order.order_no, "garments": garment + " x2"})
    return order


def seed():
    for name, label in (("admin", "Shop Owner"), ("employee", "Employee / Tailor"), ("customer", "Customer")):
        db.session.add(Role(name=name, label=label))
    for name in ("Men", "Women", "Children"):
        db.session.add(CustomerCategory(name=name))
    for name in ("Master Tailor", "Tailor", "Cutter", "Helper"):
        db.session.add(Designation(name=name))
    for name in ("Inches", "CM"):
        db.session.add(MeasurementUnit(name=name))
    for name in ("Shirt", "Kameez", "Trouser", "Shalwar", "Waistcoat", "Coat", "Kurta", "Frock"):
        db.session.add(GarmentType(name=name))
    for i, (name, badge) in enumerate(STATUSES, 1):
        db.session.add(OrderStatus(name=name, badge=badge, sort_order=i))
    for name in STYLE_CATS:
        db.session.add(StyleCategory(name=name))
    db.session.flush()

    cats = {c.name: c for c in CustomerCategory.query.all()}
    templates = {}
    for cat_name, fields in (("Men", MEN), ("Women", WOMEN), ("Children", CHILD)):
        t = MeasurementTemplate(name="%s measurements" % cat_name, category_id=cats[cat_name].id)
        db.session.add(t)
        db.session.flush()
        for order_no, (label, required) in enumerate(fields, 1):
            db.session.add(MeasurementField(template_id=t.id, label=label, is_required=bool(required),
                                            sort_order=order_no))
        templates[cat_name] = t
    db.session.flush()
    for i, (name, cat, desc) in enumerate(STYLES, 1):
        image_name = name.lower().replace(" ", "-")
        db.session.add(Style(code="STY-%04d" % i, name=name, category_id=cat, description=desc,
                             image_path="images/styles/sty-%04d-%s.png" % (i, image_name)))

    add_user("admin", "admin123", "Shop Owner", "admin")
    designation = Designation.query.filter_by(name="Master Tailor").one()
    employees = []
    for i, (username, name, phone) in enumerate((("tailor1", "Usman Tailor", "03001234567"),
                                                 ("tailor2", "Imran Cutter", "03007654321")), 1):
        user = add_user(username, "tailor123", name, "employee")
        emp = Employee(user_id=user.id, employee_code="EMP-%04d" % i, phone=phone, address="Lahore",
                       designation_id=designation.id)
        db.session.add(emp)
        db.session.flush()
        log_action("CREATE", "Employee", emp.id, new={"employee_code": emp.employee_code, "full_name": name})
        employees.append(emp)

    inches = MeasurementUnit.query.filter_by(name="Inches").one()
    customers = []
    for i, (username, name, phone, cat) in enumerate((("cust1", "Ali Raza", "03111111111", "Men"),
                                                      ("cust2", "Ayesha Khan", "03222222222", "Women"),
                                                      ("cust3", "Hamza Ahmed", "03333333333", "Children")), 1):
        user = add_user(username, "cust123", name, "customer")
        c = Customer(user_id=user.id, customer_code="CUS-%04d" % i, phone=phone, address="Model Town, Lahore",
                     category_id=cats[cat].id)
        db.session.add(c)
        db.session.flush()
        log_action("CREATE", "Customer", c.id, new={"customer_code": c.customer_code, "full_name": name})
        customers.append(c)
    add_measurement(customers[0], templates["Men"], [18, 40, 34, 40, 16, 25, 9, 30, 40, 24, 16, 8], inches, "Slim fit")
    add_measurement(customers[1], templates["Women"], [15, 36, 30, 38, 17, 22, 9, 38, 7, 6, 7, 20, 38, 37], inches)
    add_measurement(customers[2], templates["Children"], [12, 26, 24, 16, 22, 22, 11], inches)

    suit = ReferenceSuit(customer_id=customers[0].id, garment_type_id=GarmentType.query.filter_by(name="Coat").one().id,
                         title="Navy blue coat (perfect fit)", description="Brought by customer",
                         fitting_notes="Keep shoulder exactly as this coat.")
    db.session.add(suit)
    db.session.flush()
    log_action("CREATE", "ReferenceSuit", suit.id, new={"title": suit.title})

    o1 = add_order(customers[0], employees[0], "Shirt", "In Progress", 5)
    add_order(customers[1], employees[0], "Kameez", "Ready for Pickup", 2, fabric=("Lawn", "Pink"))
    add_order(customers[0], employees[1], "Coat", "Assigned", 9, method="REFERENCE_SUIT", suit=suit, fabric=("Wool", "Navy"))
    add_order(customers[2], None, "Waistcoat", "Pending", 12, fabric=("Cotton", "Grey"))
    db.session.add(Notification(user_id=customers[0].user_id, title="Order received",
                                message="We received your order %s." % o1.order_no, link="/my/orders/%d" % o1.id))
    db.session.commit()


if __name__ == "__main__":
    app = create_app()
    with app.app_context():
        if "--reset" in sys.argv:
            db.drop_all()
        db.create_all()
        if Role.query.count():
            print("Database already has data. Use: python seed.py --reset")
        else:
            seed()
            print("Done. Tables created and demo data added.")
            print("Admin:    admin / admin123")
            print("Employee: tailor1 / tailor123   (tailor2 / tailor123)")
            print("Customer: cust1 / cust123       (cust2, cust3 / cust123)")
