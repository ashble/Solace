"""Seed demo accounts, therapist availability, bookings, chats, and reports."""

import json
import os
import sys
from datetime import datetime, timedelta, timezone

from werkzeug.security import generate_password_hash

BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from app import app  # noqa: E402
from extensions import db  # noqa: E402
from models import (  # noqa: E402
    Appointment,
    Conversation,
    Message,
    Report,
    TherapistAvailability,
    TherapistProfile,
    TherapistVerification,
    User,
    UserProfile,
)

MANILA_TIME = timezone(timedelta(hours=8), "Asia/Manila")
DEMO_PASSWORD = "solace1234"


def get_or_create_user(name, email, role, status="active"):
    user = User.query.filter(db.func.lower(User.email) == email.lower()).first()
    if user:
        return user, False
    user = User(
        name=name,
        email=email.lower(),
        password_hash=generate_password_hash(DEMO_PASSWORD),
        role=role,
        status=status,
    )
    db.session.add(user)
    db.session.flush()
    return user, True


def ensure_profile(user, data):
    if UserProfile.query.filter_by(user_id=user.id).first():
        return
    db.session.add(UserProfile(user_id=user.id, data=json.dumps(data)))


def ensure_availability(therapist_id):
    if TherapistAvailability.query.filter_by(therapist_id=therapist_id).first():
        return
    for weekday in range(7):
        db.session.add(
            TherapistAvailability(
                therapist_id=therapist_id,
                weekday=weekday,
                start_time="08:00",
                end_time="18:00",
            )
        )


def seed():
    with app.app_context():
        db.create_all()

        client, _ = get_or_create_user("Alex Rivera", "client@solace.com", "client", "active")
        ensure_profile(
            client,
            {
                "name": client.name,
                "email": client.email,
                "profile_type": "Anonymous Profile",
                "bio": "Taking things one step at a time.",
                "privacy": "Anonymous to other users",
                "timezone": "Asia/Manila",
                "contact_preference": "Email",
            },
        )

        for peer_name, peer_email in [
            ("Maya Chen", "maya.chen@solace.com"),
            ("Liam Cruz", "liam.cruz@solace.com"),
            ("Samira Patel", "samira.patel@solace.com"),
        ]:
            peer, _ = get_or_create_user(peer_name, peer_email, "client", "active")
            ensure_profile(
                peer,
                {
                    "name": peer.name,
                    "email": peer.email,
                    "profile_type": "Standard Profile",
                    "bio": "Looking for mindful support and peer conversations.",
                    "privacy": "Anonymous to other users",
                    "timezone": "Asia/Manila",
                    "contact_preference": "In-app Messages",
                },
            )

        admin, _ = get_or_create_user("Solace Administrator", "admin@solace.com", "admin", "active")
        ensure_profile(
            admin,
            {
                "name": admin.name,
                "email": admin.email,
                "title": "System Administrator",
                "department": "Trust and Safety",
            },
        )

        therapist_one, _ = get_or_create_user("Dr. Elena Vance", "elena.vance@solace.com", "therapist", "active")
        if not TherapistProfile.query.filter_by(user_id=therapist_one.id).first():
            db.session.add(
                TherapistProfile(
                    user_id=therapist_one.id,
                    practice_name="Clinical Psychologist",
                    bio="Specializing in cognitive behavioral therapy, stress recovery, and anxiety support.",
                    specialties="Anxiety, CBT, Stress Management",
                    languages="English, Filipino",
                    location="Online",
                    session_fee=1500.00,
                    is_listed=True,
                )
            )
        if not TherapistVerification.query.filter_by(user_id=therapist_one.id).first():
            db.session.add(
                TherapistVerification(
                    user_id=therapist_one.id,
                    license_number="PRC-0045120",
                    specialization="Anxiety & CBT",
                    experience_years=7,
                    status="approved",
                    reviewed_at=datetime.utcnow(),
                )
            )
        ensure_availability(therapist_one.id)

        therapist_two, _ = get_or_create_user("Dr. Marcus Reyes", "marcus.reyes@solace.com", "therapist", "active")
        if not TherapistProfile.query.filter_by(user_id=therapist_two.id).first():
            db.session.add(
                TherapistProfile(
                    user_id=therapist_two.id,
                    practice_name="Counseling Psychologist",
                    bio="Helping young adults navigate burnout, grief, and life transitions.",
                    specialties="Depression, Mindfulness, Burnout",
                    languages="English",
                    location="Online & In-Person",
                    session_fee=1800.00,
                    is_listed=True,
                )
            )
        if not TherapistVerification.query.filter_by(user_id=therapist_two.id).first():
            db.session.add(
                TherapistVerification(
                    user_id=therapist_two.id,
                    license_number="PRC-0061290",
                    specialization="Mindfulness & Burnout",
                    experience_years=5,
                    status="approved",
                    reviewed_at=datetime.utcnow(),
                )
            )
        ensure_availability(therapist_two.id)

        therapist_demo, _ = get_or_create_user("Dr. Clara Santos", "therapist@solace.com", "therapist", "active")
        if not TherapistProfile.query.filter_by(user_id=therapist_demo.id).first():
            db.session.add(
                TherapistProfile(
                    user_id=therapist_demo.id,
                    practice_name="Licensed Therapist",
                    bio="Compassionate support for stress, academic pressure, and personal growth.",
                    specialties="Stress, Relationships, Self-Care",
                    languages="English, Filipino",
                    location="Online",
                    session_fee=1400.00,
                    is_listed=True,
                )
            )
        if not TherapistVerification.query.filter_by(user_id=therapist_demo.id).first():
            db.session.add(
                TherapistVerification(
                    user_id=therapist_demo.id,
                    license_number="PRC-0073115",
                    specialization="Stress & Relationships",
                    experience_years=4,
                    status="approved",
                    reviewed_at=datetime.utcnow(),
                )
            )
        ensure_availability(therapist_demo.id)

        pending_therapist, _ = get_or_create_user("Dr. Zayne Li", "zayne.li@solace.com", "therapist", "pending")
        if not TherapistProfile.query.filter_by(user_id=pending_therapist.id).first():
            db.session.add(
                TherapistProfile(
                    user_id=pending_therapist.id,
                    practice_name="Licensed Clinical Therapist",
                    bio="Focused on mood regulation and behavioral counseling.",
                    specialties="Anxiety, Depression",
                    languages="English",
                    location="Online",
                    session_fee=1600.00,
                    is_listed=False,
                )
            )
        if not TherapistVerification.query.filter_by(user_id=pending_therapist.id).first():
            db.session.add(
                TherapistVerification(
                    user_id=pending_therapist.id,
                    license_number="PRC-0098421",
                    specialization="Anxiety & Mood Disorders",
                    experience_years=6,
                    status="pending",
                )
            )

        db.session.flush()

        if Appointment.query.count() == 0:
            now_local = datetime.now(MANILA_TIME).replace(minute=0, second=0, microsecond=0)
            tomorrow_10 = (now_local + timedelta(days=1)).replace(hour=10)
            day2_14 = (now_local + timedelta(days=2)).replace(hour=14)
            yesterday_11 = (now_local - timedelta(days=1)).replace(hour=11)

            sample_bookings = [
                (tomorrow_10, "Confirmed", "Online consultation", "Initial check-in session"),
                (day2_14, "Pending", "Online consultation", "Follow-up anxiety coping strategies"),
                (yesterday_11, "Completed", "Online consultation", "Intake assessment completed"),
            ]
            for dt, status, session_type, notes in sample_bookings:
                db.session.add(
                    Appointment(
                        client_id=client.id,
                        therapist_id=therapist_one.id,
                        client_name=client.name,
                        therapist_name=therapist_one.name,
                        client_email=client.email,
                        date=dt.date().isoformat(),
                        time=dt.strftime("%I:%M %p").lstrip("0"),
                        scheduled_at=dt.astimezone(timezone.utc).isoformat(),
                        duration_minutes=50,
                        status=status,
                        session_type=session_type,
                        notes=notes,
                    )
                )

        conv = Conversation.query.filter_by(client_id=client.id, therapist_id=therapist_one.id).first()
        if not conv:
            conv = Conversation(client_id=client.id, therapist_id=therapist_one.id)
            db.session.add(conv)
            db.session.flush()
            db.session.add_all(
                [
                    Message(
                        conversation_id=conv.id,
                        sender_id=therapist_one.id,
                        body="Hello Alex! Feel free to share anything you'd like us to cover before tomorrow's session.",
                    ),
                    Message(
                        conversation_id=conv.id,
                        sender_id=client.id,
                        body="Hi Dr. Vance, thank you! I'd like to talk about managing exam stress this week.",
                    ),
                ]
            )

        if Report.query.count() == 0:
            db.session.add_all(
                [
                    Report(
                        reporter_id=client.id,
                        reporter_identifier="Alex Rivera",
                        reporter_role="client",
                        reporter_is_anonymous=False,
                        reported_user_identifier="Anonymous 359",
                        concern_type="Harassment or Bullying",
                        description="Repeated unsolicited messages after asking them to stop.",
                        severity="urgent",
                        status="pending",
                    ),
                    Report(
                        reporter_is_anonymous=True,
                        reported_user_identifier="Anonymous 964",
                        concern_type="Spam / Off-topic links",
                        description="Posted promotional links inside peer support chat.",
                        severity="normal",
                        status="pending",
                    ),
                    Report(
                        reporter_is_anonymous=True,
                        reported_user_identifier="Anonymous 179",
                        concern_type="Inappropriate Language",
                        description="Resolved warning issued for profanity.",
                        severity="normal",
                        status="resolved",
                        resolved_at=datetime.utcnow(),
                    ),
                ]
            )

        db.session.commit()
        print("Seeded Solace database successfully.")
        print(f"  Client   : {client.email} / {DEMO_PASSWORD}")
        print(f"  Therapist: {therapist_demo.email} / {DEMO_PASSWORD}")
        print(f"  Therapist: {therapist_one.email} / {DEMO_PASSWORD}")
        print(f"  Therapist: {therapist_two.email} / {DEMO_PASSWORD}")
        print(f"  Pending  : {pending_therapist.email} / {DEMO_PASSWORD} (awaiting verification)")
        print(f"  Admin    : {admin.email} / {DEMO_PASSWORD}")


if __name__ == "__main__":
    seed()
