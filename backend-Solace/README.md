# Solace database configuration

Run Flask from this directory. The Flask app still serves the templates and static files in the sibling frontend directory.

| Environment | SOLACE_ENV | DATABASE_URL | SECRET_KEY |
| --- | --- | --- | --- |
| Laptop | local (default) | Local PostgreSQL, such as the database solace_local | Stable private local value if sessions should survive restarts |
| Codespaces | development | Development Neon endpoint, database, and credentials | Stable development secret |
| Render | production | Separate production Neon endpoint, database, and credentials | Stable random production value of at least 32 characters |

PostgreSQL URLs using postgres://, postgresql://, or postgresql+psycopg:// are accepted. Use the Neon-issued parameters and store credentials in Codespaces secrets or in Render's environment settings. Restart Codespaces after adding secrets. Use development credentials in Codespaces and production credentials only in Render or an approved production migration session. The application cannot determine whether a valid URL belongs to the intended Neon project, so verify the project, endpoint, database, and role before any migration.

Install the pinned dependencies with python -m pip install -r requirements.txt. The app can start before the schema exists. It does not create tables at startup. Check the tracked revision with python -m flask --app app db heads. For later migration approval, use the direct PostgreSQL endpoint, confirm the target, and apply the reviewed revision with python -m flask --app app db upgrade head. Compare python -m flask --app app db current with the head afterward.

The initial revision creates a fresh schema. Existing SQLite files are left intact. Moving legacy account or appointment data requires a separate reviewed import. Use a new session signing key when switching an existing installation to a fresh PostgreSQL database. This invalidates SQLite-era cookies whose user IDs might otherwise match new accounts. The downgrade drops the active tables and is destructive if they contain data.

For Render, build and start from the repository root.

```sh
python -m pip install -r backend-Solace/requirements.txt
gunicorn --chdir backend-Solace --bind "0.0.0.0:$PORT" app:app
```
