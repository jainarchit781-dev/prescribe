import json
from datetime import datetime, timezone

from flask_login import UserMixin
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import check_password_hash, generate_password_hash

db = SQLAlchemy()


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(160), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(256), nullable=False)
    role = db.Column(db.String(16), nullable=False)  # doctor | patient | pharmacist | admin

    # Doctor fields
    specialization = db.Column(db.String(120))
    registration_no = db.Column(db.String(60))
    clinic_name = db.Column(db.String(160))
    clinic_address = db.Column(db.String(240))

    # Pharmacist fields
    pharmacy_name = db.Column(db.String(160))
    pharmacy_license = db.Column(db.String(60))

    # Approval (doctors & pharmacists require admin verification)
    approved = db.Column(db.Boolean, default=True, nullable=False)

    # Patient health profile fields
    age = db.Column(db.Integer)
    gender = db.Column(db.String(20))
    phone = db.Column(db.String(30))
    blood_group = db.Column(db.String(10))
    weight_kg = db.Column(db.Float)
    allergies = db.Column(db.String(400), default="")
    chronic_conditions = db.Column(db.String(400), default="")
    emergency_contact = db.Column(db.String(120))

    # Two-Factor Authentication (TOTP)
    totp_secret = db.Column(db.String(64))
    totp_enabled = db.Column(db.Boolean, default=False, nullable=False)
    recovery_codes_json = db.Column(db.Text, default="[]")

    created_at = db.Column(db.DateTime, default=utcnow)

    def set_password(self, pw: str):
        self.password_hash = generate_password_hash(pw)

    def check_password(self, pw: str) -> bool:
        return check_password_hash(self.password_hash, pw)

    def get_recovery_codes(self) -> list[str]:
        try:
            return json.loads(self.recovery_codes_json or "[]")
        except Exception:
            return []

    def consume_recovery_code(self, code: str) -> bool:
        cleaned = (code or "").strip().upper()
        codes = self.get_recovery_codes()
        for idx, hashed in enumerate(codes):
            if check_password_hash(hashed, cleaned):
                codes.pop(idx)
                self.recovery_codes_json = json.dumps(codes)
                return True
        return False


class Prescription(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    rx_code = db.Column(db.String(32), unique=True, index=True)
    doctor_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    patient_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    diagnosis = db.Column(db.String(300), nullable=False)
    vitals = db.Column(db.String(200), default="")
    notes = db.Column(db.Text, default="")
    follow_up = db.Column(db.Date)

    status = db.Column(db.String(20), default="active", nullable=False)  # active | dispensed | revoked
    version = db.Column(db.Integer, default=1, nullable=False)

    safety_alerts_json = db.Column(db.Text, default="[]")
    override_reason = db.Column(db.String(400), default="")

    content_hash = db.Column(db.String(64), default="")
    qr_token = db.Column(db.String(128), default="")

    dispensed_by_id = db.Column(db.Integer, db.ForeignKey("user.id"))
    dispensed_at = db.Column(db.DateTime)
    dispense_notes = db.Column(db.String(300), default="")

    revoked_at = db.Column(db.DateTime)
    revoke_reason = db.Column(db.String(300), default="")

    created_at = db.Column(db.DateTime, default=utcnow)
    updated_at = db.Column(db.DateTime, default=utcnow, onupdate=utcnow)

    doctor = db.relationship("User", foreign_keys=[doctor_id])
    patient = db.relationship("User", foreign_keys=[patient_id])
    dispensed_by = db.relationship("User", foreign_keys=[dispensed_by_id])
    items = db.relationship(
        "PrescriptionItem", backref="prescription", cascade="all, delete-orphan"
    )
    versions = db.relationship(
        "PrescriptionVersion",
        backref="prescription",
        cascade="all, delete-orphan",
        order_by="PrescriptionVersion.version.desc()",
    )
    dose_logs = db.relationship(
        "DoseLog", backref="prescription", cascade="all, delete-orphan"
    )

    @property
    def safety_alerts(self) -> list[dict]:
        try:
            return json.loads(self.safety_alerts_json or "[]")
        except Exception:
            return []


class PrescriptionItem(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    prescription_id = db.Column(
        db.Integer, db.ForeignKey("prescription.id"), nullable=False
    )
    medicine = db.Column(db.String(160), nullable=False)
    dosage = db.Column(db.String(80), default="")
    frequency = db.Column(db.String(80), default="")
    duration = db.Column(db.String(80), default="")
    timing = db.Column(db.String(80), default="")


class PrescriptionVersion(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    prescription_id = db.Column(
        db.Integer, db.ForeignKey("prescription.id"), nullable=False
    )
    version = db.Column(db.Integer, nullable=False)
    diagnosis = db.Column(db.String(300), nullable=False)
    vitals = db.Column(db.String(200), default="")
    notes = db.Column(db.Text, default="")
    follow_up = db.Column(db.Date)
    items_json = db.Column(db.Text, nullable=False)
    safety_alerts_json = db.Column(db.Text, default="[]")
    override_reason = db.Column(db.String(400), default="")
    content_hash = db.Column(db.String(64), default="")
    edit_reason = db.Column(db.String(300), default="")
    created_at = db.Column(db.DateTime, default=utcnow)

    @property
    def items_list(self) -> list[dict]:
        try:
            return json.loads(self.items_json or "[]")
        except Exception:
            return []


class ClinicalTemplate(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    doctor_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    name = db.Column(db.String(120), nullable=False)
    diagnosis = db.Column(db.String(300), nullable=False)
    notes = db.Column(db.Text, default="")
    items_json = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow)

    @property
    def items_list(self) -> list[dict]:
        try:
            return json.loads(self.items_json or "[]")
        except Exception:
            return []


class DoseLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    prescription_id = db.Column(
        db.Integer, db.ForeignKey("prescription.id"), nullable=False
    )
    patient_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    medicine = db.Column(db.String(160), nullable=False)
    taken_date = db.Column(db.Date, nullable=False)
    slot = db.Column(db.String(20), nullable=False)  # Morning | Afternoon | Night
    taken_at = db.Column(db.DateTime, default=utcnow)


class AuditLog(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    seq = db.Column(db.Integer, unique=True, nullable=False, index=True)
    prev_hash = db.Column(db.String(64), nullable=False)
    entry_hash = db.Column(db.String(64), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    actor_id = db.Column(db.Integer)
    actor_email = db.Column(db.String(160), default="system")
    actor_role = db.Column(db.String(20), default="system")
    action = db.Column(db.String(60), nullable=False, index=True)
    target_type = db.Column(db.String(40), default="")
    target_id = db.Column(db.String(40), default="")
    details = db.Column(db.Text, default="")
    ip_address = db.Column(db.String(64), default="")
