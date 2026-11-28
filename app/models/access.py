"""Login accounts and the people behind them (customers, employees)."""
from flask_login import UserMixin
from werkzeug.security import check_password_hash, generate_password_hash

from app import db
from app.models.base import BaseModel


class Role(BaseModel):
    __tablename__ = "roles"
    name = db.Column(db.String(30), unique=True, nullable=False)   # admin / employee / customer
    label = db.Column(db.String(60))


class User(UserMixin, BaseModel):
    """One login account. Customers and employees each link to one user."""
    __tablename__ = "users"
    username = db.Column(db.String(50), unique=True, nullable=False)
    email = db.Column(db.String(254), unique=True)
    password_hash = db.Column(db.String(255), nullable=False)
    full_name = db.Column(db.String(100), nullable=False)
    role_id = db.Column(db.Integer, db.ForeignKey("roles.id"), nullable=False)
    is_enabled = db.Column(db.Boolean, default=True, nullable=False)

    role = db.relationship("Role")

    def set_password(self, raw):
        self.password_hash = generate_password_hash(raw)

    def check_password(self, raw):
        return check_password_hash(self.password_hash, raw)

    @property
    def is_active(self):  # used by Flask-Login
        return self.is_enabled and not self.is_deleted

    @property
    def role_name(self):
        return self.role.name


class LoginLog(BaseModel):
    __tablename__ = "login_logs"
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"))
    username = db.Column(db.String(50))
    success = db.Column(db.Boolean, default=False)
    ip_address = db.Column(db.String(45))


class CustomerCategory(BaseModel):
    """Men / Women / Children - decides which measurement template is used."""
    __tablename__ = "customer_categories"
    name = db.Column(db.String(30), unique=True, nullable=False)


class Customer(BaseModel):
    __tablename__ = "customers"
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), unique=True, nullable=False)
    customer_code = db.Column(db.String(20), unique=True, nullable=False)
    phone = db.Column(db.String(20), unique=True, nullable=False)
    address = db.Column(db.String(255))
    category_id = db.Column(db.Integer, db.ForeignKey("customer_categories.id"), nullable=False)

    user = db.relationship("User", backref=db.backref("customer", uselist=False))
    category = db.relationship("CustomerCategory")

    @property
    def full_name(self):
        return self.user.full_name

    @property
    def current_measurement(self):
        from app.models.measurement import Measurement
        return (Measurement.query.filter_by(customer_id=self.id, is_current=True, is_deleted=False)
                .order_by(Measurement.version_no.desc()).first())


class Designation(BaseModel):
    __tablename__ = "designations"
    name = db.Column(db.String(50), unique=True, nullable=False)


class Employee(BaseModel):
    __tablename__ = "employees"
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), unique=True, nullable=False)
    employee_code = db.Column(db.String(20), unique=True, nullable=False)
    phone = db.Column(db.String(20), nullable=False)
    address = db.Column(db.String(255))
    designation_id = db.Column(db.Integer, db.ForeignKey("designations.id"), nullable=False)

    user = db.relationship("User", backref=db.backref("employee", uselist=False))
    designation = db.relationship("Designation")

    @property
    def full_name(self):
        return self.user.full_name
