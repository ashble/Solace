from sqlalchemy import CheckConstraint, Index, func

from extensions import db

BIGINT_PK = db.BigInteger().with_variant(db.Integer(), "sqlite")


class User(db.Model):
    __tablename__ = "users"
    id = db.Column(BIGINT_PK, db.Identity(always=False), primary_key=True)
    name = db.Column(db.Text, nullable=False)
    email = db.Column(db.Text, nullable=False)
    password_hash = db.Column(db.Text, nullable=False)
    role = db.Column(db.Text, nullable=False)
    status = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=func.now())

    __table_args__ = (
        CheckConstraint("role IN ('client', 'therapist', 'admin')", name="ck_users_role"),
        CheckConstraint("status IN ('active', 'pending', 'suspended', 'flagged')", name="ck_users_status"),
        Index("uq_users_email_lower", func.lower(email), unique=True),
    )
