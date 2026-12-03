from datetime import date, datetime, timedelta, timezone

from flask import Blueprint, jsonify, request
from auth_helpers import current_user, csrf_required, role_required
from extensions import db
from models import Appointment, TherapistAvailability, TherapistProfile, TherapistUnavailableDate, User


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
    """Return 15-minute-start slots, published windows, and occupied intervals for a date."""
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
                       availability_configured=False, is_blocked_date=False, duration_minutes=duration,
                       windows=[], occupied=[], slots=[])

    is_blocked = TherapistUnavailableDate.query.filter_by(
        therapist_id=therapist_id, unavailable_date=selected_date.isoformat()
    ).first() is not None
    if is_blocked:
        return jsonify(date=selected_date.isoformat(), timezone="Asia/Manila",
                       availability_configured=True, is_blocked_date=True, duration_minutes=duration,
                       windows=[], occupied=[], slots=[])

    bookings = Appointment.query.filter(
        Appointment.therapist_id == therapist_id,
        db.func.lower(Appointment.status).in_(["pending", "confirmed"]),
    ).all()
    occupied = []
    occupied_payload = []
    day_start_local = datetime.combine(selected_date, datetime.min.time(), tzinfo=MANILA_TIME)
    day_end_local = day_start_local + timedelta(days=1)
    for booking in bookings:
        try:
            start = _appointment_start(booking)
        except (TypeError, ValueError):
            continue
        end = start + timedelta(minutes=booking.duration_minutes or 50)
        start_local = start.astimezone(MANILA_TIME)
        end_local = end.astimezone(MANILA_TIME)
        if end_local > day_start_local and start_local < day_end_local:
            occupied.append((start, end))
            clipped_start = max(start_local, day_start_local)
            clipped_end = min(end_local, day_end_local)
            end_hhmm = "24:00" if clipped_end == day_end_local else clipped_end.strftime("%H:%M")
            occupied_payload.append({
                "start_time": clipped_start.strftime("%H:%M"),
                "end_time": end_hhmm,
            })

    now = datetime.now(UTC)
    slots = []
    windows_payload = [{"start_time": w.start_time, "end_time": w.end_time} for w in windows]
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
            cursor += timedelta(minutes=15)
    slots.sort()
    occupied_payload.sort(key=lambda item: item["start_time"])
    return jsonify(date=selected_date.isoformat(), timezone="Asia/Manila",
                   availability_configured=True, is_blocked_date=False, duration_minutes=duration,
                   windows=windows_payload, occupied=occupied_payload, slots=slots)


@availability_bp.get("/therapists/<int:therapist_id>/availability/calendar")
def public_calendar_summary(therapist_id):
    """Return configured weekdays and specifically blocked dates for a month (YYYY-MM)."""
    user = current_user()
    is_own = bool(user and user.role == "therapist" and user.id == therapist_id)
    if not is_own and not _therapist_is_public(therapist_id):
        return jsonify(error="Therapist is unavailable."), 404
    month_str = str(request.args.get("month", "")).strip()
    if month_str:
        try:
            year, month = map(int, month_str.split("-"))
            date(year, month, 1)
            prefix = f"{year:04d}-{month:02d}-"
        except (TypeError, ValueError):
            return jsonify(error="Provide a valid month (YYYY-MM)."), 400
    else:
        today_local = datetime.now(MANILA_TIME).date()
        prefix = f"{today_local.year:04d}-{today_local.month:02d}-"

    weekdays = sorted({
        row.weekday for row in TherapistAvailability.query.filter_by(therapist_id=therapist_id).all()
    })
    blocked_rows = TherapistUnavailableDate.query.filter(
        TherapistUnavailableDate.therapist_id == therapist_id,
        TherapistUnavailableDate.unavailable_date.startswith(prefix),
    ).order_by(TherapistUnavailableDate.unavailable_date.asc()).all()
    return jsonify(
        timezone="Asia/Manila",
        availability_configured=len(weekdays) > 0,
        available_weekdays=weekdays,
        blocked_dates=[r.unavailable_date for r in blocked_rows],
    )


def _find_future_conflicts(therapist_id, is_still_valid):
    now_utc = datetime.now(UTC)
    active_appts = Appointment.query.filter(
        Appointment.therapist_id == therapist_id,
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
        if not is_still_valid(start_local, end_local):
            conflicts.append({
                "appointment_id": appt.id,
                "client": appt.client_name or (f"Client #{appt.client_id}" if appt.client_id else "Client"),
                "date": appt.date,
                "time": appt.time,
                "status": appt.status,
            })
    return conflicts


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

    conflicts = _find_future_conflicts(
        user.id,
        lambda start_local, end_local: any(
            w_day == start_local.weekday()
            and w_start <= start_local.time()
            and end_local.date() == start_local.date()
            and end_local.time() <= w_end
            for w_day, w_start, w_end in parsed
        ),
    )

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


@availability_bp.get("/therapists/me/unavailable-dates")
@role_required("therapist")
def own_unavailable_dates():
    user = current_user()
    rows = TherapistUnavailableDate.query.filter_by(therapist_id=user.id).order_by(
        TherapistUnavailableDate.unavailable_date.asc()
    ).all()
    return jsonify(dates=[row.unavailable_date for row in rows])


@availability_bp.put("/therapists/me/unavailable-dates")
@csrf_required
@role_required("therapist")
def replace_own_unavailable_dates():
    user = current_user()
    payload = request.get_json(silent=True) or {}
    raw_dates = payload.get("dates")
    if not isinstance(raw_dates, list) or len(raw_dates) > 365:
        return jsonify(error="dates must be an array with no more than 365 entries."), 400

    parsed_dates = set()
    for raw in raw_dates:
        if not isinstance(raw, str):
            return jsonify(error="Each date must use YYYY-MM-DD format."), 400
        try:
            parsed_d = date.fromisoformat(raw.strip())
        except ValueError:
            return jsonify(error=f"Invalid date '{raw}'. Use YYYY-MM-DD format."), 400
        parsed_dates.add(parsed_d.isoformat())

    conflicts = _find_future_conflicts(
        user.id,
        lambda start_local, _end_local: start_local.date().isoformat() not in parsed_dates,
    )
    if conflicts:
        return jsonify(
            error="Cannot mark these dates unavailable because existing appointments are scheduled on them. Please resolve them in Appointments first.",
            conflicts=conflicts,
        ), 409

    TherapistUnavailableDate.query.filter_by(therapist_id=user.id).delete(synchronize_session=False)
    db.session.add_all([
        TherapistUnavailableDate(therapist_id=user.id, unavailable_date=d_str)
        for d_str in sorted(parsed_dates)
    ])
    db.session.commit()
    return own_unavailable_dates()
