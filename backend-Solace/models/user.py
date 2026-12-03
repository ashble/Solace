from datetime import datetime
from extensions import db

ONLINE_WINDOW_SECONDS = 300


class User(db.Model):
    __tablename__ = 'users'

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False, default='client') # 'client', 'therapist', 'admin'
    status = db.Column(db.String(20), nullable=False, default='active') # 'active', 'pending', 'suspended', 'flagged'
    last_seen_at = db.Column(db.DateTime, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    # Relationships
    therapist_profile = db.relationship('TherapistProfile', backref='user', uselist=False, cascade="all, delete-orphan")
    therapist_verifications = db.relationship('TherapistVerification', backref='user', cascade="all, delete-orphan")

    @property
    def is_online(self):
        if self.status != 'active' or not self.last_seen_at:
            return False
        return (datetime.utcnow() - self.last_seen_at).total_seconds() <= ONLINE_WINDOW_SECONDS
