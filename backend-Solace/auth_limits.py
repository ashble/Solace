"""Shared fixed-window limits for public authentication forms."""

import hashlib
import hmac
import ipaddress
from math import ceil
from time import time

from flask import current_app, request
from sqlalchemy import CheckConstraint, extract, func, select, text

from extensions import db


WINDOW_SECONDS = 300
SOURCE_BUCKETS = 65_536
# Each action has a separate source range and one site-wide bucket.
POLICIES = {"login": (0, 15, 300), "register": (1, 8, 100)}


class AuthAttemptBucket(db.Model):
    __tablename__ = "auth_attempt_buckets"
    bucket = db.Column(db.Integer, primary_key=True, autoincrement=False)
    window_id = db.Column(db.BigInteger, nullable=False)
    attempts = db.Column(db.Integer, nullable=False)
    __table_args__ = (
        CheckConstraint("bucket BETWEEN -2 AND 131071", name="ck_auth_attempt_bucket_range"),
        CheckConstraint("window_id >= 0 AND attempts BETWEEN 1 AND 300", name="ck_auth_attempt_counter"),
    )


_RESERVE = text("""
    INSERT INTO auth_attempt_buckets (bucket, window_id, attempts)
    VALUES (:bucket, :window, 1)
    ON CONFLICT (bucket) DO UPDATE SET
        window_id = excluded.window_id,
        attempts = CASE WHEN auth_attempt_buckets.window_id < excluded.window_id
                        THEN 1 ELSE auth_attempt_buckets.attempts + 1 END
    WHERE auth_attempt_buckets.window_id < excluded.window_id
       OR (auth_attempt_buckets.window_id = excluded.window_id
           AND auth_attempt_buckets.attempts < :limit)
    RETURNING window_id
""")


def request_source():
    try:
        peer = ipaddress.ip_address(request.remote_addr or "")
    except ValueError:
        return "unknown"
    if peer in current_app.config.get("AUTH_TRUSTED_PROXIES", ()):
        # The immediate trusted ingress must append or replace this value.
        forwarded = request.headers.get("X-Forwarded-For", "").rsplit(",", 1)[-1].strip()
        try:
            peer = ipaddress.ip_address(forwarded)
        except ValueError:
            pass
    if isinstance(peer, ipaddress.IPv6Address):
        if peer.ipv4_mapped:
            return str(peer.ipv4_mapped)
        return str(ipaddress.IPv6Network((int(peer), 64), strict=False))
    return str(peer)


def retry_after(action):
    """Reserve an attempt in both buckets, or return seconds until retry."""
    action_index, source_limit, global_limit = POLICIES[action]
    digest = hmac.digest(current_app.secret_key.encode("utf-8"),
                         request_source().encode("ascii"), hashlib.sha256)
    source_bucket = action_index * SOURCE_BUCKETS + int.from_bytes(digest[:2], "big")
    with db.engine.connect() as connection, connection.begin() as transaction:
        postgres = connection.dialect.name == "postgresql"
        if postgres:
            connection.exec_driver_sql("SET LOCAL statement_timeout = '2s'")
            connection.exec_driver_sql("SET LOCAL lock_timeout = '1s'")
            now = connection.scalar(text("SELECT EXTRACT(EPOCH FROM clock_timestamp())"))
        else:
            now = time()
        window = int(now) // WINDOW_SECONDS
        for bucket, limit in ((source_bucket, source_limit), (-1 - action_index, global_limit)):
            if connection.scalar(_RESERVE, {"bucket": bucket, "window": window, "limit": limit}) is None:
                # PostgreSQL still holds the rejected upsert's conflicting row lock here.
                denied = select(AuthAttemptBucket.window_id).where(AuthAttemptBucket.bucket == bucket)
                if postgres:
                    denied_window, denied_at = connection.execute(
                        denied.add_columns(extract("epoch", func.clock_timestamp())),
                    ).one()
                else:
                    denied_window, denied_at = connection.execute(denied).scalar_one(), time()
                transaction.rollback()
                return max(1, ceil((denied_window + 1) * WINDOW_SECONDS - denied_at))
    return None
