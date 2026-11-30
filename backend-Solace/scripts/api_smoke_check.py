"""Run basic HTTP checks against a running Solace backend."""

import argparse
import json
import sys
from http.cookiejar import CookieJar
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener


def request(opener, base_url, path):
    req = Request(
        f"{base_url.rstrip('/')}{path}",
        headers={"Accept": "application/json"},
        method="GET",
    )
    try:
        with opener.open(req, timeout=5) as response:
            return response.status, response.read().decode("utf-8")
    except HTTPError as error:
        return error.code, error.read().decode("utf-8")


def check(name, actual_status, expected_status, body, validate=None):
    passed = actual_status == expected_status
    data = None
    try:
        data = json.loads(body) if body else {}
    except json.JSONDecodeError:
        passed = False

    if passed and validate:
        try:
            validate(data)
        except (AssertionError, KeyError, TypeError, ValueError):
            passed = False

    label = "PASS" if passed else "FAIL"
    print(f"[{label}] {name} (HTTP {actual_status}; expected {expected_status})")
    if not passed and body:
        print(f"       Response: {body[:300]}")
    return passed


def validate_therapists(data):
    assert isinstance(data.get("therapists"), list)


def validate_csrf(data):
    assert isinstance(data.get("csrf_token"), str) and data["csrf_token"]


def validate_anonymous_user(data):
    assert data.get("user") is None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:5000", help="Flask server URL")
    args = parser.parse_args()

    opener = build_opener()
    passed = 0
    total = 0

    def run(name, path, expected, validate=None):
        nonlocal passed, total
        try:
            status, body = request(opener, args.base_url, path)
        except URLError as error:
            print(f"[FAIL] {name} (could not reach {args.base_url}: {error.reason})")
            total += 1
            return
        total += 1
        passed += check(name, status, expected, body, validate)

    run(
        "Therapist directory responds with a list",
        "/api/therapists",
        200,
        validate_therapists,
    )
    run(
        "CSRF endpoint issues a token",
        "/api/csrf",
        200,
        validate_csrf,
    )
    run(
        "Current-user endpoint rejects an anonymous session",
        "/api/auth/me",
        401,
        validate_anonymous_user,
    )
    run(
        "Bookings endpoint requires an authenticated session",
        "/api/bookings",
        401,
    )
    run(
        "Conversations endpoint requires an authenticated session",
        "/api/conversations",
        401,
    )

    print(f"\nSmoke check result: {passed}/{total} passed")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
