from extensions import db


class TherapistAvailability(db.Model):
    """A recurring weekly availability window, expressed in Asia/Manila time."""
    __tablename__ = "therapist_availability"

    id = db.Column(db.Integer, primary_key=True)
    therapist_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    weekday = db.Column(db.Integer, nullable=False)  # Monday=0 through Sunday=6
    start_time = db.Column(db.String(5), nullable=False)  # HH:MM, 24-hour local time
    end_time = db.Column(db.String(5), nullable=False)


class TherapistUnavailableDate(db.Model):
    """A specific calendar date marked unavailable by a therapist (Asia/Manila)."""
    __tablename__ = "therapist_unavailable_dates"
    __table_args__ = (
        db.UniqueConstraint("therapist_id", "unavailable_date", name="uq_therapist_unavailable_date"),
    )

    id = db.Column(db.Integer, primary_key=True)
    therapist_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    unavailable_date = db.Column(db.String(10), nullable=False)  # YYYY-MM-DD


