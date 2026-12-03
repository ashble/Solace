from datetime import datetime
from extensions import db


class AdminTwoFactor(db.Model):
    """Stores TOTP two-factor authentication state for admin accounts."""
    __tablename__ = "admin_two_factor"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), unique=True, nullable=False)
    secret = db.Column(db.String(64), nullable=True)
    pending_secret = db.Column(db.String(64), nullable=True)
    enabled = db.Column(db.Boolean, nullable=False, default=False)
    verified_at = db.Column(db.DateTime, nullable=True)
    updated_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)
