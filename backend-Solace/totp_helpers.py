"""RFC 6238 TOTP helpers using Python standard library only."""

import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote


def generate_totp_secret():
    """Generate a random 160-bit Base32 secret (no padding)."""
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def _hotp(secret, counter, digits=6):
    padded = secret.strip().upper()
    padded += "=" * ((8 - len(padded) % 8) % 8)
    key = base64.b32decode(padded, casefold=True)
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(code_int % (10**digits)).zfill(digits)


def verify_totp(secret, code, window=1, period=30):
    """Verify a 6-digit TOTP code allowing +/- `window` 30-second steps."""
    if not secret:
        return False
    cleaned = str(code or "").strip().replace(" ", "")
    if not cleaned.isdigit() or len(cleaned) != 6:
        return False
    current_step = int(time.time() // period)
    for delta in range(-window, window + 1):
        expected = _hotp(secret, current_step + delta)
        if hmac.compare_digest(expected, cleaned):
            return True
    return False


def build_otpauth_uri(secret, account_email, issuer="Solace"):
    label = quote(f"{issuer}:{account_email}")
    return f"otpauth://totp/{label}?secret={secret}&issuer={quote(issuer)}&algorithm=SHA1&digits=6&period=30"
