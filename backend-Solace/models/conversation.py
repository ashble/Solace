from datetime import datetime
from extensions import db


class Conversation(db.Model):
    __tablename__ = "conversations"

    id = db.Column(db.Integer, primary_key=True)
    client_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    therapist_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    conversation_type = db.Column(db.String(20), nullable=False, default="peer")
    appointment_id = db.Column(db.Integer, db.ForeignKey("appointments.id"), nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    __table_args__ = (db.UniqueConstraint("client_id", "therapist_id", name="uq_conversation_participants"),)
    client = db.relationship("User", foreign_keys=[client_id])
    therapist = db.relationship("User", foreign_keys=[therapist_id])
    appointment = db.relationship("Appointment", foreign_keys=[appointment_id])
    messages = db.relationship("Message", backref="conversation", lazy=True, cascade="all, delete-orphan")


class Message(db.Model):
    __tablename__ = "messages"

    id = db.Column(db.Integer, primary_key=True)
    conversation_id = db.Column(db.Integer, db.ForeignKey("conversations.id"), nullable=False, index=True)
    sender_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False)
    body = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow, index=True)
    sender = db.relationship("User")
