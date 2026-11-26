import unittest
from datetime import date, datetime, timezone
from unittest.mock import patch

from appointment_times import BOOKING_TIMEZONE, appointment_sort_key, appointment_start, booking_now
from routes.therapist_routes import upcoming_appointments


class AppointmentTimezoneTests(unittest.TestCase):
    def test_clock_requests_manila_explicitly_and_changes_day_at_utc_1600(self):
        class SimulatedUtcHostClock(datetime):
            instant = datetime(2030, 1, 1, 15, 59, tzinfo=timezone.utc)

            @classmethod
            def now(cls, tz=None):
                if tz is None:
                    return cls.instant.replace(tzinfo=None)
                return cls.instant.astimezone(tz)

        with patch("appointment_times.datetime", SimulatedUtcHostClock):
            self.assertEqual(booking_now().isoformat(), "2030-01-01T23:59:00+08:00")
            SimulatedUtcHostClock.instant = datetime(2030, 1, 1, 16, 0, tzinfo=timezone.utc)
            self.assertEqual(SimulatedUtcHostClock.now().date(), date(2030, 1, 1))
            self.assertEqual(booking_now().isoformat(), "2030-01-02T00:00:00+08:00")
            self.assertEqual(booking_now().tzinfo.key, "Asia/Manila")

    def test_slot_epoch_is_independent_of_utc_host_interpretation(self):
        class RejectNaiveTimestamp(datetime):
            def timestamp(self):
                if self.tzinfo is None:
                    raise AssertionError("Naive timestamp would depend on host timezone")
                return super().timestamp()

        with patch("appointment_times.datetime", RejectNaiveTimestamp):
            start = appointment_start(date(2030, 1, 2), "8:00 AM")
            self.assertIs(start.tzinfo, BOOKING_TIMEZONE)
            expected = datetime(2030, 1, 2, tzinfo=timezone.utc)
            self.assertEqual(start.astimezone(timezone.utc), expected)
            self.assertEqual(appointment_sort_key("2030-01-02", "8:00 AM"), expected.timestamp())
            self.assertEqual(appointment_sort_key("invalid", "8:00 AM"), 0)

    def test_upcoming_uses_manila_slot_instants_and_preserves_confirmed_filter(self):
        def row(day, slot, status):
            return {"sort_key": appointment_sort_key(day, slot), "status": status}

        past = row("2030-01-01", "5:00 PM", "Confirmed")
        boundary = row("2030-01-02", "8:00 AM", "Confirmed")
        future = row("2030-01-02", "9:00 AM", "Confirmed")
        pending = row("2030-01-02", "10:00 AM", "Pending")
        now = datetime(2030, 1, 2, tzinfo=timezone.utc).astimezone(BOOKING_TIMEZONE)
        self.assertEqual(upcoming_appointments([past, boundary, future, pending], now), [boundary, future])
