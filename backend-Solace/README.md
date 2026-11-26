# Solace database configuration

Run Flask from this directory. Keep `backend-Solace` and `frontend-Solace` next to each other in the checkout. Both `frontend-Solace/templates` and `frontend-Solace/static` must exist at startup. Flask stops with an error if either directory is missing or points elsewhere. Keep public assets under `frontend-Solace/static`. Backend files and links that leave the static directory are outside the public asset root.

| Environment | SOLACE_ENV | DATABASE_URL | SECRET_KEY |
| --- | --- | --- | --- |
| Laptop | local (default) | Local PostgreSQL, such as the database solace_local | Stable private local value if sessions should survive restarts |
| Codespaces | development | Development Neon endpoint, database, and credentials | Stable development secret |
| Render | production | Separate production Neon endpoint, database, and credentials | Stable random production value of at least 32 characters |

PostgreSQL URLs using postgres://, postgresql://, or postgresql+psycopg:// are accepted. Use the Neon-issued parameters and store credentials in Codespaces secrets or in Render's environment settings. Restart Codespaces after adding secrets. Use development credentials in Codespaces and production credentials only in Render or an approved production migration session. The application cannot determine whether a valid URL belongs to the intended Neon project, so verify the project, endpoint, database, and role before any migration.

Install the pinned dependencies with python -m pip install -r requirements.txt. The app can start before the schema exists. It does not create tables at startup. Check the tracked revision with python -m flask --app app db heads. For later migration approval, use the direct PostgreSQL endpoint, confirm the target, and apply the reviewed revision with python -m flask --app app db upgrade head. Compare python -m flask --app app db current with the head afterward.

The initial revision creates a fresh schema. Existing SQLite files are left intact. Moving legacy account or appointment data requires a separate reviewed import. Use a new session signing key when switching an existing installation to a fresh PostgreSQL database. This invalidates SQLite-era cookies whose user IDs might otherwise match new accounts. The downgrade drops the active tables and is destructive if they contain data.

## Health checks

- `GET /health/live` returns HTTP 200 when Flask can serve a request. It does not connect to the database.
- `GET /health/ready` returns HTTP 200 when the configured database is reachable and its applied Alembic heads match the checked-in migration heads. It returns a generic HTTP 503 if the database is unavailable, the version table is missing, or the revisions differ. This checks revision state and does not inspect every application table.
- Readiness never creates tables or runs migrations. PostgreSQL readiness queries run in a read-only transaction with a two-second statement timeout. The existing engine pool uses a ten-second checkout timeout. The PostgreSQL connection timeout defaults to ten seconds and accepts explicit URL values between two and thirty seconds.

After the service and database are configured, use `/health/ready` as the database-aware health-check path. Use `/health/live` when you only want to check the web process.

For Render, build and start from the repository root.

```sh
python -m pip install -r backend-Solace/requirements.txt
gunicorn --chdir backend-Solace --bind "0.0.0.0:$PORT" app:app
```

## Public release configuration

Select Python 3.12 for the Render build. Keep the repository root selected and
both project directories available. Use the platform-provided `PORT`, set
`SOLACE_ENV` to production, and configure `SECRET_KEY` and `DATABASE_URL` in the
service's secret environment. Keep Flask debugging disabled. Verify HTTPS and the
Secure, HttpOnly, SameSite=Lax session cookie on the intended domain.

Apply `0002_auth_attempt_buckets` through a separately approved migration run
using the direct Neon endpoint and a migration owner. The web process does not
migrate. Its runtime role needs database CONNECT, schema USAGE, SELECT on
`alembic_version`, SELECT/INSERT/UPDATE on the application tables and on
`auth_attempt_buckets`, and USAGE on the two application identity sequences.
The limiter needs no identity sequence or DELETE grant. Verify these grants and
`/health/ready` before routing traffic. Keep the legacy SQLite artifacts local
and outside deployable source. Removing them from the current tree leaves older
Git history intact.

Login permits 15 attempts per source bucket and 300 service-wide per five-minute
window. Registration permits eight per source bucket and 100 service-wide.
Each CSRF-valid POST consumes an attempt, including successful and invalid
submissions. An exhausted window returns 429 with Retry-After. Counts live in
PostgreSQL and are shared across processes. The database clock sets the window
and atomic reservations enforce both limits. Expired counts are overwritten on
reuse. The key space allows at most 131,074 rows, with no raw addresses,
credentials, or email addresses stored. Source limits can be shared by NAT
users, IPv6 /64 prefixes, or hash collisions. Fixed windows can allow bursts at
the boundary, and a burst can temporarily exhaust the service-wide budget.
On denial the limiter reads the rejecting bucket's window and PostgreSQL time
again. Retry-After rounds up to whole seconds with a one-second minimum if the
window has already expired by the time it is measured.

The PostgreSQL reservation transaction uses a fixed two-second statement
timeout and one-second lock timeout. The settings apply to the limiter
connection for that transaction only. Known transient database failures,
including a timeout obtaining a connection from the pool, stop authentication
and return a generic HTTP 503. A full rate-limit bucket still returns 429.
The timeouts are initial values for a small site. Verify actual PostgreSQL
contention, timeout behavior, and connection recovery in an isolated rehearsal.

By default the limiter uses the socket peer address and ignores forwarded
headers. If Render proxies traffic, verify the actual ingress topology and
client address behavior before opening the site. Set
`SOLACE_AUTH_TRUSTED_PROXIES` only to verified immediate proxy IPs (a comma-separated
list) if the proxy appends the verified source address as the rightmost
`X-Forwarded-For` value or replaces the header with it. Keep that setting empty
if this guarantee or stable peer addresses are unavailable. In that case
proxied clients may share one source bucket. Validate source separation and
spoof resistance at the ingress before public launch. This setting affects
rate limiting only and grants no access to protected pages.
