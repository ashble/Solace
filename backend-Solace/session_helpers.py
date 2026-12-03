import secrets
from datetime import datetime, timedelta, timezone

MANILA_TIME = timezone(timedelta(hours=8), "Asia/Manila")
ALLOWED_SESSION_TYPES = {"Chat", "Video Call", "In-Person"}


def therapist_has_office(profile):
    if not profile or not profile.location:
        return False
    loc = profile.location.lower()
    return any(term in loc for term in ("in-person", "in person", "office", "clinic"))


def allowed_session_types_for(profile):
    types = ["Video Call", "Chat"]
    if therapist_has_office(profile):
        types.append("In-Person")
    return types


def normalize_session_type(raw_value):
    cleaned = str(raw_value or "").strip().lower()
    if not cleaned or cleaned in {"video", "video call", "online", "online consultation"}:
        return "Video Call"
    if cleaned in {"chat", "text", "text chat", "messaging"}:
        return "Chat"
    if cleaned in {"in-person", "in person", "in_person", "office"}:
        return "In-Person"
    return None


def is_video_session(appointment):
    return bool(appointment and "video" in (appointment.session_type or "").lower())


def ensure_meeting_link(appointment):
    if is_video_session(appointment) and not appointment.meeting_link:
        appointment.meeting_link = f"https://meet.jit.si/solace-session-{appointment.id}-{secrets.token_hex(6)}"
    return appointment.meeting_link


def appointment_window_utc(appointment):
    if appointment.scheduled_at:
        parsed = datetime.fromisoformat(str(appointment.scheduled_at).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=MANILA_TIME)
        start_utc = parsed.astimezone(timezone.utc)
    else:
        parsed = datetime.strptime(f"{appointment.date} {appointment.time}", "%Y-%m-%d %I:%M %p")
        start_utc = parsed.replace(tzinfo=MANILA_TIME).astimezone(timezone.utc)
    duration = appointment.duration_minutes or 50
    end_utc = start_utc + timedelta(minutes=duration)
    unlock_utc = start_utc - timedelta(minutes=10)
    return start_utc, unlock_utc, end_utc


def session_window_state(appointment, now_utc=None):
    if not appointment:
        return False, "missing", None, None
    now_utc = now_utc or datetime.now(timezone.utc)
    start_utc, unlock_utc, end_utc = appointment_window_utc(appointment)
    status = (appointment.status or "").lower()
    if status != "confirmed":
        return False, status or "pending", unlock_utc, end_utc
    if now_utc < unlock_utc:
        return False, "upcoming", unlock_utc, end_utc
    if now_utc <= end_utc:
        return True, "active", unlock_utc, end_utc
    return False, "ended", unlock_utc, end_utc
