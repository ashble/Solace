from sqlalchemy import CheckConstraint, Index, func, text

from extensions import db
from models.user import BIGINT_PK


class AccountProfile(db.Model):
    __tablename__ = "account_profiles"
    user_id = db.Column(BIGINT_PK, db.ForeignKey("users.id"), primary_key=True)
    data = db.Column(db.Text, nullable=False)
    user = db.relationship("User")


class Appointment(db.Model):
    __tablename__ = "appointments"
    id = db.Column(BIGINT_PK, db.Identity(always=False), primary_key=True)
    client = db.Column(db.Text, nullable=False)
    client_email = db.Column(db.Text, nullable=False, server_default="client@solace.com")
    therapist = db.Column(db.Text, nullable=False)
    date = db.Column(db.Text, nullable=False)
    time = db.Column(db.Text, nullable=False)
    session_type = db.Column(db.Text, nullable=False, server_default="Online consultation")
    status = db.Column(db.Text, nullable=False, server_default="Pending")
    notes = db.Column(db.Text, server_default="")
    created_at = db.Column(db.DateTime(timezone=True), nullable=False, server_default=func.now())
    client_id = db.Column(BIGINT_PK, db.ForeignKey("users.id"))
    therapist_id = db.Column(BIGINT_PK, db.ForeignKey("users.id"))
    client_account = db.relationship("User", foreign_keys=[client_id])
    therapist_account = db.relationship("User", foreign_keys=[therapist_id])

    __table_args__ = (
        CheckConstraint("status IN ('Pending', 'Confirmed', 'Completed', 'Cancelled')",
                        name="ck_appointments_status"),
        Index("appointments_client", client_id, date),
        Index("appointments_therapist", therapist_id, date),
        Index("uq_appointments_confirmed_slot", therapist_id, date, time, unique=True,
              postgresql_where=text("status = 'Confirmed' AND client_id IS NOT NULL"),
              sqlite_where=text("status = 'Confirmed' AND client_id IS NOT NULL")),
        Index("uq_appointments_pending_request", client_id, therapist_id, date, time, unique=True,
              postgresql_where=text("status = 'Pending'"), sqlite_where=text("status = 'Pending'")),
    )
