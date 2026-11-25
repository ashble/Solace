import json

from extensions import db
from models.account import AccountProfile


PROFILE_DEFAULTS = {
    "client": {
        "name": "Client pseudonym",
        "email": "",
        "profile_type": "Anonymous Profile",
        "bio": "",
        "privacy": "Anonymous to other users",
        "timezone": "Asia/Manila",
        "contact_preference": "Email",
    },
    "therapist": {
        "name": "Therapist profile",
        "email": "",
        "title": "Therapist",
        "bio": "",
        "education": "Not provided yet",
        "specialty": "Not provided yet",
        "certifications": "Not provided yet",
        "availability": "Not provided yet",
        "license": "",
        "session_format": "Online and in person",
    },
    "admin": {
        "name": "Administrator profile",
        "email": "",
        "title": "System Administrator",
        "bio": "",
        "department": "Not configured",
        "access_level": "Not configured",
        "security_status": "Not configured",
        "notification_email": True,
        "notification_security": True,
        "notification_reports": True,
    },
}


def saved_profile(account):
    row = db.session.get(AccountProfile, account.id)
    data = json.loads(row.data) if row else {}
    return {
        **PROFILE_DEFAULTS[account.role],
        "name": account.name,
        **data,
        "email": account.email,
    }
