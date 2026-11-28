"""Import every model so SQLAlchemy knows about all tables."""
from app.models.base import BaseModel, current_user_id, utcnow  # noqa: F401
from app.models.access import (Role, User, LoginLog, CustomerCategory, Customer,  # noqa: F401
                               Designation, Employee)
from app.models.measurement import (MeasurementUnit, MeasurementTemplate, MeasurementField,  # noqa: F401
                                    Measurement, MeasurementValue, MeasurementRequest,
                                    MeasurementRequestValue, ReferenceSuit, ReferenceSuitImage)
from app.models.catalog import GarmentType, StyleCategory, Style, StyleRequest  # noqa: F401
from app.models.order import (OrderStatus, Order, OrderItem, GarmentReferenceImage, StitchingProofImage, Fabric, FabricImage,  # noqa: F401
                              OrderAssignment, OrderStatusHistory, OrderChangeRequest,
                              PENDING_GROUP, PROGRESS_GROUP, COMPLETED_GROUP, DELIVERED_GROUP)
from app.models.system import Notification, AuditLog  # noqa: F401
