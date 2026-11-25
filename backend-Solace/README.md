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
