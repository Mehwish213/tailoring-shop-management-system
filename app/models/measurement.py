"""Measurements are VERSIONED: a change always creates a new Measurement row."""
from app import db
from app.models.base import BaseModel


class MeasurementUnit(BaseModel):
    __tablename__ = "measurement_units"
    name = db.Column(db.String(20), unique=True, nullable=False)   # Inches / CM


class MeasurementTemplate(BaseModel):
    """One template per customer category (Men, Women, Children)."""
    __tablename__ = "measurement_templates"
    name = db.Column(db.String(60), nullable=False)
    category_id = db.Column(db.Integer, db.ForeignKey("customer_categories.id"), unique=True, nullable=False)

    category = db.relationship("CustomerCategory")
    fields = db.relationship("MeasurementField", order_by="MeasurementField.sort_order")


class MeasurementField(BaseModel):
    __tablename__ = "measurement_fields"
    template_id = db.Column(db.Integer, db.ForeignKey("measurement_templates.id"), nullable=False)
    label = db.Column(db.String(60), nullable=False)
    is_required = db.Column(db.Boolean, default=False)
    sort_order = db.Column(db.Integer, default=0)


class Measurement(BaseModel):
    """Header of one measurement version for a customer."""
    __tablename__ = "measurements"
    customer_id = db.Column(db.Integer, db.ForeignKey("customers.id"), nullable=False)
    template_id = db.Column(db.Integer, db.ForeignKey("measurement_templates.id"), nullable=False)
    unit_id = db.Column(db.Integer, db.ForeignKey("measurement_units.id"), nullable=False)
    version_no = db.Column(db.Integer, nullable=False, default=1)
    is_current = db.Column(db.Boolean, default=True)
    measured_by = db.Column(db.Integer, db.ForeignKey("users.id"))     # staff who took/verified it
    measured_on = db.Column(db.Date)
    source = db.Column(db.String(30), default="STAFF")                 # STAFF or CUSTOMER_REQUEST
    notes = db.Column(db.Text)                                         # "Additional Notes"

    customer = db.relationship("Customer", backref="measurements")
    template = db.relationship("MeasurementTemplate")
    unit = db.relationship("MeasurementUnit")
    taken_by = db.relationship("User", foreign_keys=[measured_by])
    values = db.relationship("MeasurementValue", backref="measurement",
                             order_by="MeasurementValue.id")

    __table_args__ = (db.UniqueConstraint("customer_id", "version_no", name="uq_customer_version"),)

    def value_map(self):
        return {v.field_id: v.value for v in self.values}


class MeasurementValue(BaseModel):
    __tablename__ = "measurement_values"
    measurement_id = db.Column(db.Integer, db.ForeignKey("measurements.id"), nullable=False)
    field_id = db.Column(db.Integer, db.ForeignKey("measurement_fields.id"), nullable=False)
    value = db.Column(db.Float, nullable=False)

    field = db.relationship("MeasurementField")


class MeasurementRequest(BaseModel):
    """Customer-submitted measurements wait here until staff verify them."""
    __tablename__ = "measurement_requests"
    customer_id = db.Column(db.Integer, db.ForeignKey("customers.id"), nullable=False)
    request_type = db.Column(db.String(20), default="NEW", nullable=False)
    base_measurement_id = db.Column(db.Integer, db.ForeignKey("measurements.id"))
    template_id = db.Column(db.Integer, db.ForeignKey("measurement_templates.id"), nullable=False)
    unit_id = db.Column(db.Integer, db.ForeignKey("measurement_units.id"), nullable=False)
    assigned_to = db.Column(db.Integer, db.ForeignKey("users.id"))     # reviewing employee (may be empty)
    request_state = db.Column(db.String(30), default="PENDING_VERIFICATION", nullable=False)
    customer_note = db.Column(db.Text)
    reviewed_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    reviewed_at = db.Column(db.DateTime)
    review_note = db.Column(db.Text)
    measurement_id = db.Column(db.Integer, db.ForeignKey("measurements.id"))   # version created on approval

    customer = db.relationship("Customer", backref="measurement_requests")
    base_measurement = db.relationship("Measurement", foreign_keys=[base_measurement_id])
    template = db.relationship("MeasurementTemplate")
    unit = db.relationship("MeasurementUnit")
    reviewer = db.relationship("User", foreign_keys=[reviewed_by])
    assignee = db.relationship("User", foreign_keys=[assigned_to])
    measurement = db.relationship("Measurement", foreign_keys=[measurement_id])
    values = db.relationship("MeasurementRequestValue", backref="request")

    def value_map(self):
        return {v.field_id: v.value for v in self.values}


class MeasurementRequestValue(BaseModel):
    __tablename__ = "measurement_request_values"
    request_id = db.Column(db.Integer, db.ForeignKey("measurement_requests.id"), nullable=False)
    field_id = db.Column(db.Integer, db.ForeignKey("measurement_fields.id"), nullable=False)
    value = db.Column(db.Float, nullable=False)

    field = db.relationship("MeasurementField")


class ReferenceSuit(BaseModel):
    """An already-stitched garment the customer brought as a fitting reference."""
    __tablename__ = "reference_suits"
    customer_id = db.Column(db.Integer, db.ForeignKey("customers.id"), nullable=False)
    garment_type_id = db.Column(db.Integer, db.ForeignKey("garment_types.id"), nullable=False)
    title = db.Column(db.String(100), nullable=False)
    description = db.Column(db.Text)
    fitting_notes = db.Column(db.Text)

    customer = db.relationship("Customer", backref="reference_suits")
    garment_type = db.relationship("GarmentType")
    images = db.relationship("ReferenceSuitImage", backref="suit")


class ReferenceSuitImage(BaseModel):
    __tablename__ = "reference_suit_images"
    suit_id = db.Column(db.Integer, db.ForeignKey("reference_suits.id"), nullable=False)
    file_path = db.Column(db.String(255), nullable=False)
