# Running the backend smoke check in VS Code

This check sends read-only HTTP requests to a running Solace server. It verifies the public therapist directory and CSRF endpoint, then checks that session-protected routes reject an anonymous client. It uses only Python's standard library.

## Run it

1. Open the repository folder in VS Code.
2. Open a terminal and start the Flask app:

   ```powershell
   cd backend-Solace
   ..\.venv\Scripts\python.exe app.py
   ```

3. Open a second VS Code terminal and run the smoke check:

   ```powershell
   cd backend-Solace
   ..\.venv\Scripts\python.exe scripts\api_smoke_check.py
   ```

The command exits with code `0` when all checks pass, and `1` if a request fails. The therapist list may be empty; the check only requires the API to return a JSON list.

Expected checks:

- `GET /api/therapists` returns `200` and a `therapists` list.
- `GET /api/csrf` returns `200` and a non-empty token.
- `GET /api/auth/me`, `/api/bookings`, and `/api/conversations` return `401` without a login session.

The protected-route `401` responses are expected until the group's login/session work is connected. After authentication is integrated, add authenticated booking and conversation scenarios to the check.
