"""Orders, garments, fabrics, assignments and status history."""
from datetime import date
import json

from app import db
from app.models.base import BaseModel


class OrderStatus(BaseModel):
    __tablename__ = "order_statuses"
    name = db.Column(db.String(30), unique=True, nullable=False)
    sort_order = db.Column(db.Integer, default=0)
    badge = db.Column(db.String(20), default="secondary")   # Bootstrap colour name


# Groups used by dashboards
PENDING_GROUP = ["Pending", "Assigned"]
PROGRESS_GROUP = ["In Progress", "Quality Check"]
COMPLETED_GROUP = ["Ready for Pickup"]
DELIVERED_GROUP = ["Delivered"]


class Order(BaseModel):
    __tablename__ = "orders"
    order_no = db.Column(db.String(20), unique=True, nullable=False)       # e.g. TS-2026-0007
    customer_id = db.Column(db.Integer, db.ForeignKey("customers.id"), nullable=False)
    assigned_employee_id = db.Column(db.Integer, db.ForeignKey("employees.id"))
    order_date = db.Column(db.Date, default=date.today)
    expected_delivery = db.Column(db.Date, nullable=False)
    measurement_method = db.Column(db.String(20), nullable=False)          # MEASUREMENTS / REFERENCE_SUIT
    status_id = db.Column(db.Integer, db.ForeignKey("order_statuses.id"), nullable=False)
    special_instructions = db.Column(db.Text)

    customer = db.relationship("Customer", backref="orders")
    assigned_employee = db.relationship("Employee", backref="orders")
    order_status = db.relationship("OrderStatus")
    items = db.relationship("OrderItem", backref="order", order_by="OrderItem.id")
    history = db.relationship("OrderStatusHistory", backref="order", order_by="OrderStatusHistory.id")
    assignments = db.relationship("OrderAssignment", backref="order", order_by="OrderAssignment.id")

    @property
    def method_label(self):
        return "Reference suit" if self.measurement_method == "REFERENCE_SUIT" else "Customized measurements"

    @property
    def is_overdue(self):
        return self.order_status.name != "Delivered" and self.expected_delivery < date.today()


class OrderItem(BaseModel):
    __tablename__ = "order_items"
    order_id = db.Column(db.Integer, db.ForeignKey("orders.id"), nullable=False)
    garment_type_id = db.Column(db.Integer, db.ForeignKey("garment_types.id"), nullable=False)
    quantity = db.Column(db.Integer, default=1, nullable=False)
    style_id = db.Column(db.Integer, db.ForeignKey("styles.id"))
    measurement_id = db.Column(db.Integer, db.ForeignKey("measurements.id"))        # version used
    reference_suit_id = db.Column(db.Integer, db.ForeignKey("reference_suits.id"))  # or reference suit
    special_instructions = db.Column(db.Text)

    garment_type = db.relationship("GarmentType")
    style = db.relationship("Style")
    measurement = db.relationship("Measurement")
    reference_suit = db.relationship("ReferenceSuit")
    fabrics = db.relationship("Fabric", backref="item")
    reference_images = db.relationship("GarmentReferenceImage", backref="item",
                                        cascade="all")


class GarmentReferenceImage(BaseModel):
    """Immutable customer reference attachment for one garment item."""
    __tablename__ = "garment_reference_images"
    order_item_id = db.Column(db.Integer, db.ForeignKey("order_items.id"), nullable=False)
    file_path = db.Column(db.String(255), nullable=False)


class StitchingProofImage(BaseModel):
    """Tailor-uploaded photo evidence that a garment was stitched."""
    __tablename__ = "stitching_proof_images"
    order_id = db.Column(db.Integer, db.ForeignKey("orders.id"), nullable=False)
    uploader_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    file_path = db.Column(db.String(255), nullable=False)

    order = db.relationship("Order", backref="proof_images")
    uploader = db.relationship("User")


class Fabric(BaseModel):
    __tablename__ = "fabrics"
    order_item_id = db.Column(db.Integer, db.ForeignKey("order_items.id"), nullable=False)
    fabric_type = db.Column(db.String(60))
    color = db.Column(db.String(40))
    quantity_text = db.Column(db.String(40))      # optional, e.g. "4.5 meters"
    notes = db.Column(db.String(255))

    images = db.relationship("FabricImage", backref="fabric")


class FabricImage(BaseModel):
    __tablename__ = "fabric_images"
    fabric_id = db.Column(db.Integer, db.ForeignKey("fabrics.id"), nullable=False)
    file_path = db.Column(db.String(255), nullable=False)


class OrderAssignment(BaseModel):
    """Keeps the history of who the order was assigned to."""
    __tablename__ = "order_assignments"
    order_id = db.Column(db.Integer, db.ForeignKey("orders.id"), nullable=False)
    employee_id = db.Column(db.Integer, db.ForeignKey("employees.id"), nullable=False)
    is_current = db.Column(db.Boolean, default=True)

    employee = db.relationship("Employee")


class OrderStatusHistory(BaseModel):
    __tablename__ = "order_status_history"
    order_id = db.Column(db.Integer, db.ForeignKey("orders.id"), nullable=False)
    old_status_id = db.Column(db.Integer, db.ForeignKey("order_statuses.id"))
    new_status_id = db.Column(db.Integer, db.ForeignKey("order_statuses.id"), nullable=False)
    changed_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    note = db.Column(db.String(255))

    old_status = db.relationship("OrderStatus", foreign_keys=[old_status_id])
    new_status = db.relationship("OrderStatus", foreign_keys=[new_status_id])
    user = db.relationship("User", foreign_keys=[changed_by])


class OrderChangeRequest(BaseModel):
    """Customer-proposed changes remain separate until staff approve them."""
    __tablename__ = "order_change_requests"
    order_id = db.Column(db.Integer, db.ForeignKey("orders.id"), nullable=False)
    customer_id = db.Column(db.Integer, db.ForeignKey("customers.id"), nullable=False)
    assigned_to = db.Column(db.Integer, db.ForeignKey("users.id"))
    request_state = db.Column(db.String(30), default="PENDING_REVIEW", nullable=False)
    reason = db.Column(db.Text, nullable=False)
    previous_values = db.Column(db.Text, nullable=False)
    requested_values = db.Column(db.Text, nullable=False)
    reviewed_by = db.Column(db.Integer, db.ForeignKey("users.id"))
    reviewed_at = db.Column(db.DateTime)
    review_note = db.Column(db.Text)

    order = db.relationship("Order", backref="change_requests")
    customer = db.relationship("Customer")
    assignee = db.relationship("User", foreign_keys=[assigned_to])
    reviewer = db.relationship("User", foreign_keys=[reviewed_by])

    @property
    def previous(self):
        return json.loads(self.previous_values)

    @property
    def requested(self):
        return json.loads(self.requested_values)
