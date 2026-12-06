from sqlalchemy import CheckConstraint, Index, UniqueConstraint, func

from extensions import db
from models.user import BIGINT_PK


class Conversation(db.Model):
    __tablename__ = "conversations"
    id = db.Column(BIGINT_PK, db.Identity(always=False), primary_key=True)
    client_id = db.Column(BIGINT_PK, db.ForeignKey("users.id"), nullable=False)
    therapist_id = db.Column(BIGINT_PK, db.ForeignKey("users.id"), nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=func.now())
    client = db.relationship("User", foreign_keys=[client_id])
    therapist = db.relationship("User", foreign_keys=[therapist_id])
    __table_args__ = (
        UniqueConstraint("client_id", "therapist_id", name="uq_conversation_participants"),
        CheckConstraint("client_id <> therapist_id", name="ck_conversations_distinct_participants"),
        Index("ix_conversations_therapist_id", therapist_id),
    )


class Message(db.Model):
    __tablename__ = "messages"
    id = db.Column(BIGINT_PK, db.Identity(always=False), primary_key=True)
    conversation_id = db.Column(BIGINT_PK, db.ForeignKey("conversations.id"), nullable=False)
    sender_id = db.Column(BIGINT_PK, db.ForeignKey("users.id"), nullable=False)
    body = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=func.now())
    __table_args__ = (
        CheckConstraint("length(body) BETWEEN 1 AND 5000", name="ck_messages_body_length"),
        Index("ix_messages_conversation_id_id", conversation_id, id),
    )
