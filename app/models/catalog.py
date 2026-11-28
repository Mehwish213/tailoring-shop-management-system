"""Garment types and the style (design) gallery."""
from app import db
from app.models.base import BaseModel


class GarmentType(BaseModel):
    __tablename__ = "garment_types"
    name = db.Column(db.String(50), unique=True, nullable=False)


class StyleCategory(BaseModel):
    __tablename__ = "style_categories"
    name = db.Column(db.String(60), unique=True, nullable=False)


class Style(BaseModel):
    __tablename__ = "styles"
    code = db.Column(db.String(20), unique=True, nullable=False)       # Design ID
    name = db.Column(db.String(100), nullable=False)
    category_id = db.Column(db.Integer, db.ForeignKey("style_categories.id"), nullable=False)
    description = db.Column(db.String(255))
    image_path = db.Column(db.String(255))

    category = db.relationship("StyleCategory")


class StyleRequest(BaseModel):
    """Customer style request for a new garment or an existing order."""
    __tablename__ = "style_requests"
    request_no = db.Column(db.String(30), unique=True)
    customer_id = db.Column(db.Integer, db.ForeignKey("customers.id"), nullable=False)
    style_id = db.Column(db.Integer, db.ForeignKey("styles.id"), nullable=False)
    request_type = db.Column(db.String(20), nullable=False, default="NEW")
    existing_order_id = db.Column(db.Integer, db.ForeignKey("orders.id"))
    garment_type_id = db.Column(db.Integer, db.ForeignKey("garment_types.id"))
    measurement_id = db.Column(db.Integer, db.ForeignKey("measurements.id"))
    reference_image_path = db.Column(db.String(255))
    fabric_type = db.Column(db.String(60))
    fabric_color = db.Column(db.String(40))
    fabric_quantity = db.Column(db.String(40))
    fabric_notes = db.Column(db.String(255))
    note = db.Column(db.String(255))
    request_state = db.Column(db.String(30), nullable=False, default="SUBMITTED")
    assigned_employee_id = db.Column(db.Integer, db.ForeignKey("employees.id"))
    assigned_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    assigned_at = db.Column(db.DateTime)
    reviewed_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    reviewed_at = db.Column(db.DateTime)
    review_note = db.Column(db.Text)

    customer = db.relationship("Customer", backref="style_requests")
    style = db.relationship("Style")
    existing_order = db.relationship("Order", foreign_keys=[existing_order_id])
    garment_type = db.relationship("GarmentType")
    measurement = db.relationship("Measurement")
    assigned_employee = db.relationship("Employee", foreign_keys=[assigned_employee_id])
    assignee_actor = db.relationship("User", foreign_keys=[assigned_by])
    reviewer = db.relationship("User", foreign_keys=[reviewed_by])
