import ipaddress
import os
import secrets

from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


def database_config():
    environment = os.getenv("SOLACE_ENV", "local")
    if environment not in {"local", "development", "production"}:
        raise RuntimeError("SOLACE_ENV must be local, development, or production.")
    production = environment == "production" or os.getenv("SOLACE_PRODUCTION") == "1"
    secret = os.getenv("SECRET_KEY")
    if (production and (not secret or len(secret) < 32)) or (environment == "development" and not secret):
        raise RuntimeError("Set a stable SECRET_KEY (at least 32 characters in production).")

    raw_url = os.getenv("DATABASE_URL")
    if not raw_url and (production or environment != "local"):
        raise RuntimeError("DATABASE_URL is required for this Solace environment.")
    try:
        url = make_url(raw_url or "postgresql+psycopg://localhost/solace_local")
        if url.drivername not in {"postgres", "postgresql", "postgresql+psycopg"} or not url.database:
            raise ValueError
        url = url.set(drivername="postgresql+psycopg")
        if (production or environment != "local") and not (url.host and url.username and url.password):
            raise ValueError
        if url.host and url.host.endswith(".neon.tech"):
            if url.query.get("sslmode", "require") not in {"require", "verify-ca", "verify-full"}:
                raise ValueError
            if "sslmode" not in url.query:
                url = url.update_query_dict({"sslmode": "require"})
        timeout = url.query.get("connect_timeout", "10")
        if not isinstance(timeout, str) or not timeout.isascii() or not timeout.isdecimal() or not 2 <= int(timeout) <= 30:
            raise RuntimeError("DATABASE_URL connect_timeout must be between 2 and 30 seconds.")
        if "connect_timeout" not in url.query:
            url = url.update_query_dict({"connect_timeout": timeout})
    except (ArgumentError, ValueError, TypeError):
        raise RuntimeError("DATABASE_URL must be a valid PostgreSQL URL with a database name.") from None

    try:
        trusted_proxies = frozenset(
            ipaddress.ip_address(address.strip())
            for address in os.getenv("SOLACE_AUTH_TRUSTED_PROXIES", "").split(",")
            if address.strip()
        )
    except ValueError:
        raise RuntimeError("SOLACE_AUTH_TRUSTED_PROXIES must contain only proxy IP addresses.") from None

    return {
        "SQLALCHEMY_DATABASE_URI": url,
        "SQLALCHEMY_ENGINE_OPTIONS": {
            # Slot checks must see commits made by the previous holder of the therapist lock.
            "isolation_level": "READ COMMITTED",
            "pool_pre_ping": True,
            "pool_size": 3,
            "max_overflow": 2,
            "pool_timeout": 10,
            "hide_parameters": True,
        },
        "SECRET_KEY": secret or secrets.token_hex(32),
        "SESSION_COOKIE_SECURE": production,
        "AUTH_TRUSTED_PROXIES": trusted_proxies,
    }
