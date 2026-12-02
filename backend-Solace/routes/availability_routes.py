from datetime import date, datetime, timedelta, timezone

from flask import Blueprint, jsonify, request
from auth_helpers import current_user, csrf_required, role_required
from extensions import db
from models import Appointment, TherapistAvailability, TherapistProfile, User


availability_bp = Blueprint("availability", __name__, url_prefix="/api")
MANILA_TIME = timezone(timedelta(hours=8), "Asia/Manila")
UTC = timezone.utc


def _parse_clock(value):
    if not isinstance(value, str):
        raise ValueError("Times must use HH:MM 24-hour format.")
    parsed = datetime.strptime(value, "%H:%M").time()
    if parsed.strftime("%H:%M") != value:
        raise ValueError("Times must use HH:MM 24-hour format.")
    return parsed


def _appointment_start(item):
    if item.scheduled_at:
        value = datetime.fromisoformat(str(item.scheduled_at).replace("Z", "+00:00"))
        return value.replace(tzinfo=MANILA_TIME) if value.tzinfo is None else value.astimezone(UTC)
    value = datetime.strptime(f"{item.date} {item.time}", "%Y-%m-%d %I:%M %p")
    return value.replace(tzinfo=MANILA_TIME).astimezone(UTC)


def _therapist_is_public(therapist_id):
    therapist = db.session.get(User, therapist_id)
    listed = TherapistProfile.query.filter_by(user_id=therapist_id, is_listed=True).first()
    return bool(therapist and therapist.role == "therapist" and therapist.status == "active" and listed)


@availability_bp.get("/therapists/<int:therapist_id>/availability")
def public_slots(therapist_id):
    """Return 30-minute-start slots that fit windows and avoid existing bookings."""
    if not _therapist_is_public(therapist_id):
        return jsonify(error="Therapist is unavailable."), 404
    try:
        selected_date = date.fromisoformat(request.args.get("date", ""))
        duration = int(request.args.get("duration_minutes", "50"))
    except (TypeError, ValueError):
        return jsonify(error="Provide a valid date (YYYY-MM-DD) and duration_minutes."), 400
    if duration < 15 or duration > 240:
        return jsonify(error="Duration must be between 15 and 240 minutes."), 400

    windows = TherapistAvailability.query.filter_by(
        therapist_id=therapist_id, weekday=selected_date.weekday()
    ).order_by(TherapistAvailability.start_time).all()
    configured = TherapistAvailability.query.filter_by(therapist_id=therapist_id).first() is not None
    if not configured:
        return jsonify(date=selected_date.isoformat(), timezone="Asia/Manila",
                       availability_configured=False, duration_minutes=duration, slots=[])

    bookings = Appointment.query.filter(
        Appointment.therapist_id == therapist_id,
        db.func.lower(Appointment.status).in_(["pending", "confirmed"]),
    ).all()
    occupied = []
    for booking in bookings:
        try:
            start = _appointment_start(booking)
        except (TypeError, ValueError):
            continue
        if start.astimezone(MANILA_TIME).date() == selected_date or (start + timedelta(minutes=booking.duration_minutes or 50)).astimezone(MANILA_TIME).date() == selected_date:
            occupied.append((start, start + timedelta(minutes=booking.duration_minutes or 50)))

    now = datetime.now(UTC)
    slots = []
    for window in windows:
        start_clock = _parse_clock(window.start_time)
        end_clock = _parse_clock(window.end_time)
        cursor = datetime.combine(selected_date, start_clock, tzinfo=MANILA_TIME)
        window_end = datetime.combine(selected_date, end_clock, tzinfo=MANILA_TIME)
        while cursor + timedelta(minutes=duration) <= window_end:
            start_utc = cursor.astimezone(UTC)
            end_utc = start_utc + timedelta(minutes=duration)
            if start_utc > now and not any(start_utc < busy_end and end_utc > busy_start for busy_start, busy_end in occupied):
                slots.append(cursor.isoformat())
            cursor += timedelta(minutes=30)
    slots.sort()
    return jsonify(date=selected_date.isoformat(), timezone="Asia/Manila",
                   availability_configured=True, duration_minutes=duration, slots=slots)


@availability_bp.get("/therapists/me/availability")
@role_required("therapist")
def own_availability():
    user = current_user()
    rows = TherapistAvailability.query.filter_by(therapist_id=user.id).order_by(
        TherapistAvailability.weekday, TherapistAvailability.start_time
    ).all()
    return jsonify(windows=[{"weekday": row.weekday, "start_time": row.start_time,
                             "end_time": row.end_time} for row in rows])


@availability_bp.put("/therapists/me/availability")
@csrf_required
@role_required("therapist")
def replace_own_availability():
    user = current_user()
    payload = request.get_json(silent=True) or {}
    windows = payload.get("windows")
    if not isinstance(windows, list) or len(windows) > 50:
        return jsonify(error="windows must be an array with no more than 50 entries."), 400

    parsed = []
    try:
        for window in windows:
            weekday = int(window["weekday"])
            start = _parse_clock(window["start_time"])
            end = _parse_clock(window["end_time"])
            if weekday < 0 or weekday > 6 or start >= end:
                raise ValueError("Each window needs a weekday from 0 to 6 and an end after its start.")
            parsed.append((weekday, start, end))
    except (KeyError, TypeError, ValueError) as exc:
        return jsonify(error=str(exc) or "Each window requires weekday, start_time, and end_time."), 400

    for index, (weekday, start, end) in enumerate(parsed):
        if any(other_day == weekday and start < other_end and end > other_start
               for other_day, other_start, other_end in parsed[:index]):
            return jsonify(error="Availability windows on the same day cannot overlap."), 400

    now_utc = datetime.now(UTC)
    active_appts = Appointment.query.filter(
        Appointment.therapist_id == user.id,
        db.func.lower(Appointment.status).in_(["pending", "confirmed"]),
    ).order_by(Appointment.scheduled_at.asc(), Appointment.id.asc()).all()

    conflicts = []
    for appt in active_appts:
        try:
            start_utc = _appointment_start(appt)
        except (TypeError, ValueError):
            continue
        end_utc = start_utc + timedelta(minutes=appt.duration_minutes or 50)
        if end_utc <= now_utc:
            continue
        start_local = start_utc.astimezone(MANILA_TIME)
        end_local = end_utc.astimezone(MANILA_TIME)
        fits = any(
            w_day == start_local.weekday()
            and w_start <= start_local.time()
            and end_local.date() == start_local.date()
            and end_local.time() <= w_end
            for w_day, w_start, w_end in parsed
        )
        if not fits:
            conflicts.append({
                "appointment_id": appt.id,
                "client": appt.client_name or (f"Client #{appt.client_id}" if appt.client_id else "Client"),
                "date": appt.date,
                "time": appt.time,
                "status": appt.status,
            })

    if conflicts:
        return jsonify(
            error="Cannot save availability because it conflicts with existing appointments. Please resolve them in Appointments first.",
            conflicts=conflicts,
        ), 409

    TherapistAvailability.query.filter_by(therapist_id=user.id).delete(synchronize_session=False)
    db.session.add_all([
        TherapistAvailability(therapist_id=user.id, weekday=weekday,
                              start_time=start.strftime("%H:%M"), end_time=end.strftime("%H:%M"))
        for weekday, start, end in parsed
    ])
    db.session.commit()
    return own_availability()
