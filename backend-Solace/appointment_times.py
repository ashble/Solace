from datetime import date, datetime
from zoneinfo import ZoneInfo


BOOKING_TIMEZONE = ZoneInfo("Asia/Manila")


TIME_SLOTS = ("8:00 AM", "9:00 AM", "10:00 AM", "11:00 AM", "1:00 PM",
              "2:00 PM", "3:00 PM", "4:00 PM", "5:00 PM")


def booking_now():
    return datetime.now(BOOKING_TIMEZONE)


def appointment_start(day, slot):
    return datetime.combine(day, datetime.strptime(slot, "%I:%M %p").time(), tzinfo=BOOKING_TIMEZONE)


def display_appointment_date(value):
    try:
        parsed = date.fromisoformat(value)
        return f"{parsed.strftime('%B')} {parsed.day}, {parsed.year}"
    except (TypeError, ValueError):
        return value


def appointment_sort_key(date_value, time_value):
    try:
        return appointment_start(date.fromisoformat(date_value), time_value).timestamp()
    except (TypeError, ValueError):
        return 0


def appointment_summary(appointment):
    return {
        "id": appointment.id,
        "therapist": appointment.therapist,
        "display_date": display_appointment_date(appointment.date),
        "time": appointment.time,
        "status": appointment.status,
    }
