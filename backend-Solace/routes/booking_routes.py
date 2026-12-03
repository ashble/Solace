from datetime import date, datetime, timedelta, timezone
from flask import Blueprint, jsonify, request
from sqlalchemy import or_
from extensions import db
from models import Appointment, Conversation, TherapistAvailability, TherapistProfile, TherapistUnavailableDate, User
from auth_helpers import current_user, csrf_required, role_required
from session_helpers import (
    ensure_meeting_link,
    is_video_session,
    normalize_session_type,
    therapist_has_office,
)

booking_bp = Blueprint("booking", __name__, url_prefix="/api/bookings")
legacy_booking_bp = Blueprint("legacy_booking", __name__)
# Asia/Manila uses UTC+08:00 and does not observe daylight saving time. Using
# a fixed offset avoids requiring the optional Windows tzdata package.
MANILA_TIME = timezone(timedelta(hours=8), "Asia/Manila")


def as_utc(value):
    """Parse stored or submitted ISO times; treat timezone-free values as Manila time."""
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=MANILA_TIME)
    return parsed.astimezone(timezone.utc)


def appointment_start_utc(item):
    if item.scheduled_at:
        return as_utc(item.scheduled_at)
    return as_utc(datetime.strptime(f"{item.date} {item.time}", "%Y-%m-%d %I:%M %p").isoformat())


def serialize(item):
    scheduled_at = item.scheduled_at
    if not scheduled_at:
        try:
            scheduled_at = as_utc(datetime.strptime(f"{item.date} {item.time}", "%Y-%m-%d %I:%M %p").isoformat()).isoformat()
        except ValueError:
            scheduled_at = None
    return {"id": item.id, "client_id": item.client_id, "therapist_id": item.therapist_id,
            "scheduled_at": scheduled_at, "duration_minutes": item.duration_minutes,
            "status": (item.status or "pending").lower(), "session_type": item.session_type,
            "meeting_link": item.meeting_link,
            "video_url": f"/sessions/{item.id}/video" if (is_video_session(item) and (item.status or "").lower() == "confirmed") else None,
            "notes": item.notes}


@booking_bp.get("")
@role_required("client", "therapist")
def list_bookings():
    user = current_user()
    query = Appointment.query.filter_by(client_id=user.id) if user.role == "client" else Appointment.query.filter_by(therapist_id=user.id)
    return jsonify(bookings=[serialize(a) for a in query.order_by(Appointment.scheduled_at.desc()).all()])


@booking_bp.get("/availability")
@role_required("client")
def get_availability():
    therapist_id = request.args.get("therapist_id", type=int)
    date_str = str(request.args.get("date", "")).strip()
    if not therapist_id or not date_str:
        return jsonify(error="therapist_id and date are required."), 400
    try:
        date.fromisoformat(date_str)
    except ValueError:
        return jsonify(error="Invalid date format. Use YYYY-MM-DD."), 400
    therapist = db.session.get(User, therapist_id)
    therapist_profile = TherapistProfile.query.filter_by(user_id=therapist_id, is_listed=True).first()
    if not therapist or therapist.role != "therapist" or therapist.status != "active" or not therapist_profile:
        return jsonify(error="Therapist is unavailable."), 404
    booked = Appointment.query.filter(
        Appointment.therapist_id == therapist_id,
        Appointment.date == date_str,
        db.func.lower(Appointment.status).notin_(["cancelled", "declined"]),
    ).all()
    return jsonify(booked_times=[item.time for item in booked])


def _fits_therapist_availability(therapist_id, start_utc, duration_minutes):
    """Return True if [start_utc, start_utc + duration] fits a published Asia/Manila window and is not a blocked date."""
    scheduled_local = start_utc.astimezone(MANILA_TIME)
    end_local = (start_utc + timedelta(minutes=duration_minutes or 50)).astimezone(MANILA_TIME)
    if end_local.date() != scheduled_local.date():
        return False
    if TherapistUnavailableDate.query.filter_by(
        therapist_id=therapist_id, unavailable_date=scheduled_local.date().isoformat()
    ).first():
        return False
    windows = TherapistAvailability.query.filter_by(
        therapist_id=therapist_id, weekday=scheduled_local.weekday()
    ).all()
    for window in windows:
        window_start = datetime.strptime(window.start_time, "%H:%M").time()
        window_end = datetime.strptime(window.end_time, "%H:%M").time()
        if scheduled_local.time() >= window_start and end_local.time() <= window_end:
            return True
    return False


@booking_bp.post("")
@csrf_required
@role_required("client")
def create_booking():
    user = current_user()
    if user.role != "client":
        return jsonify(error="Only clients can book appointments."), 403
    payload = request.get_json(silent=True) or {}
    try:
        therapist_id = int(payload.get("therapist_id"))
        requested_time = as_utc(payload.get("scheduled_at", ""))
        duration = int(payload.get("duration_minutes", 50))
    except (TypeError, ValueError):
        return jsonify(error="A therapist_id and ISO 8601 scheduled_at are required."), 400
    if duration < 15 or duration > 240:
        return jsonify(error="Duration must be between 15 and 240 minutes."), 400
    if requested_time <= datetime.now(timezone.utc):
        return jsonify(error="Choose a future appointment time."), 400
    therapist = db.session.get(User, therapist_id)
    therapist_profile = TherapistProfile.query.filter_by(user_id=therapist_id, is_listed=True).first()
    if not therapist or therapist.role != "therapist" or therapist.status != "active" or not therapist_profile:
        return jsonify(error="Therapist is unavailable."), 404

    session_type = normalize_session_type(payload.get("session_type"))
    if not session_type:
        return jsonify(error="Choose a valid session type: Chat, Video Call, or In-Person."), 400
    if session_type == "In-Person" and not therapist_has_office(therapist_profile):
        return jsonify(error="This therapist only offers online Chat or Video Call sessions."), 400

    scheduled_local = requested_time.astimezone(MANILA_TIME)
    requested_end = requested_time + timedelta(minutes=duration)

    # Serialize concurrent booking attempts in SQLite so two simultaneous requests
    # cannot both pass the overlap check and insert conflicting appointments.
    if db.engine.dialect.name == "sqlite":
        db.session.commit()
        db.session.execute(db.text("BEGIN IMMEDIATE"))

    try:
        if not TherapistAvailability.query.filter_by(therapist_id=therapist.id).first():
            db.session.rollback()
            return jsonify(error="This time is no longer available. Please select another time."), 409
        if not _fits_therapist_availability(therapist.id, requested_time, duration):
            db.session.rollback()
            return jsonify(error="This time is no longer available. Please select another time."), 409

        existing_items = Appointment.query.filter(
            or_(Appointment.client_id == user.id, Appointment.therapist_id == therapist.id),
            db.func.lower(Appointment.status).in_(["pending", "confirmed"]),
        ).all()
        for existing in existing_items:
            try:
                existing_start = appointment_start_utc(existing)
            except (TypeError, ValueError):
                continue
            existing_end = existing_start + timedelta(minutes=existing.duration_minutes or 50)
            if requested_time < existing_end and requested_end > existing_start:
                db.session.rollback()
                return jsonify(error="This time is no longer available. Please select another time."), 409

        item = Appointment(
            client_id=user.id, therapist_id=therapist.id, client_name=user.name,
            therapist_name=therapist.name, client_email=user.email,
            date=scheduled_local.date().isoformat(), time=scheduled_local.strftime("%I:%M %p").lstrip("0"),
            scheduled_at=requested_time.isoformat(), duration_minutes=duration, status="Pending",
            session_type=session_type,
            notes=str(payload.get("notes", ""))[:2000],
        )
        db.session.add(item)
        db.session.flush()
        session_conv = Conversation.query.filter_by(client_id=user.id, therapist_id=therapist.id).first()
        if session_conv:
            session_conv.conversation_type = "session"
            session_conv.appointment_id = item.id
        else:
            db.session.add(
                Conversation(
                    client_id=user.id,
                    therapist_id=therapist.id,
                    conversation_type="session",
                    appointment_id=item.id,
                )
            )
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    return jsonify(booking=serialize(item)), 201


def _confirm_availability_error(item, user, next_status):
    if next_status != "confirmed" or user.role != "therapist":
        return None
    try:
        start_utc = appointment_start_utc(item)
    except (TypeError, ValueError):
        start_utc = None
    if start_utc and start_utc > datetime.now(timezone.utc):
        if not _fits_therapist_availability(item.therapist_id, start_utc, item.duration_minutes or 50):
            return jsonify(error="Cannot confirm this appointment because it falls outside your current availability."), 409
    return None


@booking_bp.patch("/<int:booking_id>/status")
@csrf_required
@role_required("client", "therapist")
def change_status(booking_id):
    user = current_user()
    item = db.session.get(Appointment, booking_id)
    if not item:
        return jsonify(error="Booking not found."), 404
    current_status = (item.status or "").lower()
    if user.id == item.therapist_id and user.role == "therapist":
        allowed = {"confirmed", "declined"} if current_status == "pending" else ({"completed", "cancelled"} if current_status == "confirmed" else set())
    elif user.id == item.client_id and user.role == "client":
        allowed = {"cancelled"} if current_status in {"pending", "confirmed"} else set()
    else:
        return jsonify(error="You cannot change this booking."), 403
    status = str((request.get_json(silent=True) or {}).get("status", "")).lower()
    if status not in allowed:
        return jsonify(error="Invalid booking status transition."), 400
    avail_err = _confirm_availability_error(item, user, status)
    if avail_err:
        return avail_err
    item.status = status.title()
    if item.status == "Confirmed":
        ensure_meeting_link(item)
    db.session.commit()
    return jsonify(booking=serialize(item))


@legacy_booking_bp.patch("/api/appointments/<int:booking_id>")
@csrf_required
@role_required("client", "therapist")
def update_legacy_booking(booking_id):
    """Compatibility endpoint for older dashboard controls."""
    user = current_user()
    item = db.session.get(Appointment, booking_id)
    if not item:
        return jsonify(error="Appointment not found."), 404
    requested = str((request.get_json(silent=True) or {}).get("status", "")).lower()
    if user.role == "therapist" and item.therapist_id == user.id:
        allowed = {"confirmed", "declined"} if item.status.lower() == "pending" else ({"completed", "cancelled"} if item.status.lower() == "confirmed" else set())
    elif user.role == "client" and item.client_id == user.id:
        allowed = {"cancelled"} if item.status.lower() in {"pending", "confirmed"} else set()
    else:
        return jsonify(error="You cannot change this appointment."), 403
    if requested not in allowed:
        return jsonify(error="Invalid appointment status transition."), 400
    avail_err = _confirm_availability_error(item, user, requested)
    if avail_err:
        return avail_err
    item.status = requested.title()
    if item.status == "Confirmed":
        ensure_meeting_link(item)
    db.session.commit()
    return jsonify(id=item.id, status=item.status, meeting_link=item.meeting_link)
