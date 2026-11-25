from datetime import date, datetime


TIME_SLOTS = ("8:00 AM", "9:00 AM", "10:00 AM", "11:00 AM", "1:00 PM",
              "2:00 PM", "3:00 PM", "4:00 PM", "5:00 PM")


def display_appointment_date(value):
    try:
        parsed = date.fromisoformat(value)
        return f"{parsed.strftime('%B')} {parsed.day}, {parsed.year}"
    except (TypeError, ValueError):
        return value


def appointment_sort_key(date_value, time_value):
    try:
        parsed = datetime.strptime(f"{date_value} {time_value}", "%Y-%m-%d %I:%M %p")
        return parsed.timestamp()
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
