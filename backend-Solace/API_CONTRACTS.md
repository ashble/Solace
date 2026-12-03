# Solace API Contracts

This document reflects the current API and session-gated endpoints implemented in `backend-Solace`.

All examples use the Flask app origin. JSON requests should send `Content-Type: application/json`. Endpoints marked **Session required** read the signed Flask session cookie and return `401` (for JSON/API requests) if there is no active session user. State-changing routes marked **CSRF required** require the session's token in the `X-CSRF-Token` header.

---

## Authentication, Session, and CSRF

### `GET /api/csrf`
Creates or returns the active session's CSRF token.
- **Response `200`:** `{"csrf_token": "<token>"}`

### `GET /api/auth/me` — Session optional
Returns the currently authenticated active user.
- **Response `200`:** `{"user": {"id": 12, "name": "A Client", "email": "client@example.com", "role": "client", "status": "active"}}`
- **Response `401`:** `{"user": null}`

### `POST /api/auth/login` — CSRF required
Authenticates a user with email and password and sets the session cookie. Any account (client, therapist, or admin) with TOTP 2FA enabled must also provide `totp_code`.
- **Request:** `{"email": "user@example.com", "password": "...", "totp_code": "123456"}` (`totp_code` required only when 2FA is enabled on the account)
- **Response `200`:** `{"user": {...}, "redirect": "/client" | "/therapist" | "/admin"}`
- **Errors:** `400` (missing fields), `401` (invalid credentials, or `{"error": "...", "requires_2fa": true}` when 2FA code is missing/invalid), `403` (pending/suspended/inactive account)

### `GET /api/auth/2fa/status` — Session required (all roles)
Returns the authenticated user's own 2FA enrollment state (`{"enabled": true | false}`).

### `POST /api/auth/2fa/setup` — Session and CSRF required (all roles)
Generates a pending TOTP secret for the authenticated user and returns `{"enabled": false, "manual_key", "otpauth_uri", "issuer", "account"}` (`409` if already enabled).

### `POST /api/auth/2fa/verify` — Session and CSRF required (all roles)
Verifies 6-digit `{"code": "..."}` against `pending_secret` and activates 2FA (`400` on invalid code or missing setup).

### `POST /api/auth/2fa/disable` — Session and CSRF required (all roles)
Verifies 6-digit `{"code": "..."}` against the active secret and disables 2FA (`400` on invalid code or if not enabled).

### `POST /api/auth/register` — CSRF required (JSON or `multipart/form-data`)
Registers a `client` or `therapist` account.
- **Client fields:** `name` (ignored if `anonymous` is true/1/yes/on, which assigns `anonymous#<n>`), `email`, `password` (min 8 chars), `role: "client"`.
- **Therapist fields:** `name`, `email`, `password`, `role: "therapist"`, optional `specialization`, `license_number`, `experience_years`, and `credential_document` file (`png`, `jpg`, `jpeg`, `webp`, `pdf`, max 10 MB). Creates a `pending` `User` + `TherapistVerification` record for admin review.
- **Response `201`:** Client returns `{"user": {...}, "redirect": "/client"}`; Therapist returns `{"user": {...}, "pending_verification": true, "message": "..."}`.
- **Errors:** `400` (validation error), `409` (email already registered).

### `POST /api/auth/logout` — CSRF required
Clears the current session.
- **Response `200`:** `{"ok": true, "redirect": "/login"}`

---

## Therapist Directory & Availability

### `GET /api/therapists` — Public
Returns listed, active therapists sorted by online presence and name.
- **Response `200`:** `{"therapists": [{"id", "name", "email", "title", "bio", "specialties", "languages", "location", "session_fee", "is_online", "status_label", "allowed_session_types", "has_office"}]}`

### `GET /api/therapists/me/availability` — Therapist session required
Returns the authenticated therapist's recurring weekly schedule (`Asia/Manila`, `weekday` `0` = Monday through `6` = Sunday).
- **Response `200`:** `{"windows": [{"weekday": 0, "start_time": "09:00", "end_time": "12:00"}]}`

### `PUT /api/therapists/me/availability` — Therapist session and CSRF required
Replaces the authenticated therapist's weekly schedule.
- **Request:** `{"windows": [{"weekday": 0, "start_time": "09:00", "end_time": "12:00"}]}` (max 50 entries; `HH:MM` 24-hour `Asia/Manila` local time; `start_time < end_time`; no overlapping/duplicate intervals on the same weekday). An empty array disables all days.
- **Conflict protection:** Checks all future `Pending` and `Confirmed` appointments for the therapist. If any appointment falls outside the submitted windows or on a disabled day, rejects with `409` without modifying availability or appointments:
  ```json
  {
    "error": "Cannot save availability because it conflicts with existing appointments. Please resolve them in Appointments first.",
    "conflicts": [{"appointment_id": 14, "client": "anonymous#1", "date": "2026-12-07", "time": "10:00 AM", "status": "Confirmed"}]
  }
  ```
- **Response `200`:** Same shape as `GET /api/therapists/me/availability`.
- **Errors:** `400` (invalid format/overlap), `401`/`403` (unauthenticated/non-therapist/missing CSRF), `409` (appointment conflict).

### `GET /api/therapists/me/unavailable-dates` — Therapist session required
Returns the authenticated therapist's specifically blocked calendar dates (`Asia/Manila`, `YYYY-MM-DD`).
- **Response `200`:** `{"dates": ["2026-12-10", "2026-12-24"]}`

### `PUT /api/therapists/me/unavailable-dates` — Therapist session and CSRF required
Replaces the authenticated therapist's specifically blocked calendar dates.
- **Request:** `{"dates": ["2026-12-10", "2026-12-24"]}` (max 365 entries; `YYYY-MM-DD`).
- **Conflict protection:** Checks all future `Pending` and `Confirmed` appointments for the therapist. If any appointment falls on a blocked date, rejects with `409` and `conflicts` without modifying dates or appointments.
- **Response `200`:** `{"dates": ["2026-12-10", "2026-12-24"]}`
- **Errors:** `400` (invalid date format), `401`/`403` (unauthenticated/non-therapist/missing CSRF), `409` (appointment conflict).

### `GET /api/therapists/{therapist_id}/availability?date=YYYY-MM-DD&duration_minutes=50` — Public
Returns ISO 8601 `Asia/Manila` start times every 15 minutes (`slots`), plus published `windows` and `occupied` intervals (clipped to the requested date in `Asia/Manila` from `Pending` and `Confirmed` appointments) so clients can select 15-minute `From` and `To` ranges without overlapping existing bookings.
- **Response `200`:** `{"date": "2026-12-07", "timezone": "Asia/Manila", "availability_configured": true, "is_blocked_date": false, "duration_minutes": 50, "windows": [{"start_time": "09:00", "end_time": "17:00"}], "occupied": [{"start_time": "09:00", "end_time": "10:00"}], "slots": ["2026-12-07T10:00:00+08:00"]}`
- **Errors:** `400` (invalid date/duration), `404` (therapist unavailable).

### `GET /api/therapists/{therapist_id}/availability/calendar?month=YYYY-MM` — Public (or owning therapist)
Returns configured `available_weekdays` (`0..6`) and `blocked_dates` (`YYYY-MM-DD`) in that month so calendars can gray out unavailable dates.
- **Response `200`:** `{"timezone": "Asia/Manila", "availability_configured": true, "available_weekdays": [0, 1, 2, 3, 4], "blocked_dates": ["2026-12-10"]}`

---

## Bookings & Appointments

Canonical rows live in `appointments`. Status values are `pending`, `confirmed`, `declined`, `cancelled`, and `completed` in JSON responses (stored title-cased).

### `GET /api/bookings` — Client or therapist session required
Returns bookings belonging to the authenticated client or therapist.
- **Response `200`:** `{"bookings": [{"id", "client_id", "therapist_id", "scheduled_at", "duration_minutes", "status", "session_type", "meeting_link", "video_url", "notes"}]}`

### `GET /api/bookings/availability?therapist_id={id}&date=YYYY-MM-DD` — Client session required
Returns `booked_times` (formatted time strings) for non-cancelled, non-declined appointments on that date.

### `POST /api/bookings` — Client session and CSRF required
Creates a `Pending` appointment and creates or upgrades the therapist-client `Conversation` to `"session"`.
- **Request:** `{"therapist_id": 12, "scheduled_at": "2026-12-07T09:30:00+08:00", "duration_minutes": 60, "session_type": "Video Call", "notes": "..."}`
- **Validation:** `scheduled_at` must be future (naive timestamps treated as `Asia/Manila`), `duration_minutes` `15..240`, `session_type` normalized to `Chat`, `Video Call`, or `In-Person` (`In-Person` requires an office location), must fit within the therapist's `TherapistAvailability` window, must not fall on a `TherapistUnavailableDate`, and must not overlap any `Pending` or `Confirmed` appointment for either participant. Uses SQLite `BEGIN IMMEDIATE` to serialize concurrent booking requests.
- **Response `201`:** `{"booking": {...}}`
- **Errors:** `400` (validation), `404` (therapist unavailable), `409` (`"This time is no longer available. Please select another time."` for no availability, blocked date, outside window, or overlapping appointment).

### `PATCH /api/bookings/{booking_id}/status` — Client or therapist session and CSRF required
Validates participant ownership and state transitions server-side:
- **Therapist:** `Pending -> Confirmed | Declined`, `Confirmed -> Completed | Cancelled`
- **Client:** `Pending | Confirmed -> Cancelled`
- On `Confirmed` for a `Video Call` session, generates a Jitsi `meeting_link`.
- **Availability check:** When a therapist confirms a future `Pending` appointment, verifies the appointment still fits a published `TherapistAvailability` window; returns `409` if outside availability.
- **Request:** `{"status": "confirmed"}`
- **Response `200`:** `{"booking": {...}}`
- **Errors:** `400` (invalid transition), `403` (unauthorized), `404` (not found), `409` (outside therapist availability).

### `PATCH /api/appointments/{booking_id}` — Compatibility route
Uses the same authorization, CSRF, and transition rules as `PATCH /api/bookings/{booking_id}/status`. Returns `{"id", "status", "meeting_link"}`.

---

## Conversations, Messages, and Video Sessions

### `GET /api/conversations` — Client or therapist session required
Lists conversations for the current user (`demo_unlock=1` query param or `X-Demo-Unlock: 1` header previews locked confirmed session chats).
- **Session gating:** `session` conversations are only included in `conversations` when the linked appointment is `Confirmed` and within its active window (10 minutes before start through end time), or when `demo_unlock` is enabled. Otherwise, active `Pending`/`Confirmed` sessions appear in `locked_sessions`.
- **Response `200`:** `{"conversations": [...], "locked_sessions": [...]}`

### `GET /api/conversations/candidates?q=` — Client or therapist session required
Returns up to 12 searchable chat candidates (`{"candidates": [...]}`).

### `POST /api/conversations` — Client or therapist session and CSRF required
Creates or reuses an existing `Conversation` (`peer` or `session`). Accepts `peer_id`, `client_id`, or `therapist_id`. Prevents self-chat and therapist-to-therapist conversations.
- **Response `201`:** `{"id", "client_id", "therapist_id", "category"}`

### `GET /api/conversations/{conversation_id}/messages` — Participant session required
Fetches messages (optional `limit` 1..100, `before` message ID). Returns `403` if a `session` conversation is outside its active confirmed window (unless `demo_unlock=1`), `404` if not found or not a participant.

### `POST /api/conversations/{conversation_id}/messages` — Participant session and CSRF required
Sends a message (`{"body": "..."}`, 1–5,000 chars) subject to participant and session-window checks. Returns `201 {"message": {...}}`.

### `GET /sessions/{booking_id}/video` — Participant session required (HTML)
Renders `video-session.html` with an embedded Jitsi Meet room when the appointment is `Confirmed`, `Video Call`, and within its 10-minute pre-start window (or `?demo=1`). Returns `403` for non-participants and `404` if missing.

---

## Profiles, Daily Reflections, Reports, and Admin

- **`PUT /api/profile/{role}`** (`@csrf_required`, matching active role): Updates account profile JSON and account `email` (validated for format and uniqueness across `users`, returning `400` on invalid/empty email and `409` on duplicate email).
  - **Admin restriction:** Modifying `department` is rejected with `403` and ignored.
  - **Verified therapist restrictions:** Modifying approved qualifications (`education`, `certifications`, `license`) is rejected with `403`. Service modality (`session_format`) is validated against `{"Chat and Video", "Video only", "Chat only"}` (`400` otherwise).
- **`POST /api/daily-reflection`** (`@csrf_required`, `@login_required`): Saves/updates today's reflection (`{"answer", "local_date"}`).
- **`POST /api/reports`** (`@csrf_required`, multipart): Submits an anonymous or identified safety report with optional file attachments (`png`, `jpg`, `jpeg`, `webp`, `pdf`, max 25 MB request).
- **Admin routes** (`@role_required("admin")`, `@csrf_required` on mutations):
  - `PATCH /admin/users/{user_id}/status` (allowed statuses: `active`, `flagged`, `suspended`; `pending` is rejected with `400`)
  - `PATCH /admin/reports/{report_id}/status`
  - `GET /admin/reports/{report_id}/attachments/{attachment_id}`
  - `POST /admin/therapist/verify/{verification_id}`
  - `POST /admin/therapist/reject/{verification_id}`
  - `GET /admin/therapist/document/{verification_id}/{filename}`
  - `GET /api/admin/2fa/status`: Returns `{"enabled": true | false}`.
  - `POST /api/admin/2fa/setup` (`@csrf_required`): Generates a pending TOTP secret and returns `{"enabled": false, "manual_key", "otpauth_uri", "issuer", "account"}` (`409` if already enabled).
  - `POST /api/admin/2fa/verify` (`@csrf_required`): Verifies 6-digit `{"code": "..."}` against `pending_secret` and activates 2FA (`400` on invalid code or missing setup).
  - `POST /api/admin/2fa/disable` (`@csrf_required`): Verifies 6-digit `{"code": "..."}` against active secret and disables 2FA (`400` on invalid code or if not enabled).

---

## Error Responses

JSON endpoints return `{"error": "..."}`:
- `400`: Invalid input, invalid time range, overlapping availability windows, or invalid status transition.
- `401`: Missing active session on protected endpoints.
- `403`: Role/ownership denial, invalid CSRF token, or session chat outside its active time window.
- `404`: Missing resource (or non-participant conversation access).
- `409`: Overlapping booking, booking outside therapist availability, availability update conflicting with existing appointments, duplicate email, or non-pending verification.
