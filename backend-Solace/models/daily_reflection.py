from datetime import datetime
from extensions import db


class DailyReflection(db.Model):
    """Daily client check-in answer displayed on the client dashboard."""
    __tablename__ = "daily_reflections"

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=False, index=True)
    reflection_date = db.Column(db.String(10), nullable=False)
    question = db.Column(db.String(255), nullable=False)
    answer = db.Column(db.Text, nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    __table_args__ = (
        db.UniqueConstraint("user_id", "reflection_date", name="uq_user_reflection_date"),
    )
