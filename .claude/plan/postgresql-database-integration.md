# Plan: PostgreSQL support for Spendly

Spec: `.claude/spec/postgresql-database-integration.md`. Branch: `feature/database-integration`.

## Context

Spendly stores everything in one local SQLite file. Many hosts wipe the server's disk on redeploy, which would delete all user data. We want PostgreSQL when `DATABASE_URL` is set, and unchanged SQLite behaviour when it isn't (local development and tests).

Node comparison: one `db.js` that picks `pg` or `better-sqlite3` from `process.env.DATABASE_URL`, with the same functions exported either way.

## Decisions (the spec's recommendations)

- Demo data: new `SEED_DEMO_DATA` setting (`1`/`0`). Default is on for SQLite and off for Postgres, so the public demo password never reaches a live site by accident.
- Start fresh in Postgres; don't copy local rows.
- Keep `amount` as a float and `date` as `YYYY-MM-DD` text for now.
- Any provider works (Neon, Supabase, Render); the code is the same.

## Corrections to the spec

1. **Tests could reach the real Postgres database.** `conftest.py` imports `app`, which runs `init_db()` and `seed_db()` at import, before any fixture. `DATABASE_URL` must be blanked at the top of `conftest.py`, above that import. An empty value also stops `load_dotenv()` from restoring it.
2. **The full test suite can't run on Postgres as is.** Many tests read `fetchone()[0]`, which fails on dict rows. Use one small opt-in Postgres test file instead.
3. **`created_at` must be UTC explicitly.** SQLite's `CURRENT_TIMESTAMP` is UTC; Postgres uses the session time zone.
4. **`pretty_date` wouldn't crash on a `datetime`.** It catches the `TypeError` and shows the raw value. It still needs the fix.

## Steps

### 0. Save this plan and check the baseline
- Create `.claude/plan/` and save this file there as `postgresql-database-integration.md`. (Plan mode only allows writing to Claude Code's own plans folder, so this comes first after approval.) `.gitignore` ignores `.claude/plans/`, not `.claude/plan/`, so it can be committed.
- Run `python -m pytest`; expect 119 passing. Check that `sqlite3.sqlite_version` is at least 3.35, which `RETURNING` needs.

### 1. `database/db.py`: make the code portable
- Add `get_database_url()` and `using_postgres()`. Read the environment on each call, because `load_dotenv()` runs after this module is imported.
- Import `psycopg` in a `try/except ImportError`, so SQLite works without it. If `DATABASE_URL` is set but the import failed, `get_db()` raises a clear error and never falls back to SQLite silently.
- Export `IntegrityError`: a tuple of the SQLite error, plus psycopg's when installed.
- Add `PostgresConnection` from spec 4.2 (`execute`, `executemany`, `commit`, `close`; swaps `?` for `%s`).
- `get_db()`: the Postgres branch uses `psycopg.connect(url, row_factory=dict_row, connect_timeout=10, prepare_threshold=None)`. The last option avoids problems with the providers' connection poolers.
- `init_db()`: one list of statements per database, run one at a time. Postgres uses the spec 4.6 schema, with `DEFAULT (now() AT TIME ZONE 'utc')` for both `created_at` columns.
- `seed_db()`: return early when seeding is off; use `COUNT(*) AS count` and `INSERT ... RETURNING id`.

### 2. `app.py`: remove SQLite-only code
- `register()`: add `RETURNING id`, call `.fetchone()` **before** `commit()`, and store `row["id"]` in the session. Catch `IntegrityError` imported from `database.db`.
- `list_expenses()`: `COUNT(*) AS count`, read as `["count"]`.
- `pretty_date()`: if the value is a `date` (which includes `datetime`), return `value.strftime(fmt)`.
- Remove `import sqlite3`. No other queries change.
- Run the tests; all 119 must still pass.

### 3. `requirements.txt`
- Add `psycopg[binary]`, pinned to the current release that supports the installed Python.
- **You run** `python -m pip install -r requirements.txt`, then `python -c "import psycopg"`.
- **Risk:** this package contains compiled DLLs, and Windows already blocks `pip.exe` on this laptop. If the import is blocked, stop and decide; `pg8000` (pure Python) is the fallback and would change the adapter.

### 4. Tests
- `tests/conftest.py`: set `os.environ["DATABASE_URL"] = ""` before importing `app`.
- New `tests/test_db.py` (no server needed):
  - an unset or empty URL gives SQLite
  - the adapter converts placeholders (fake connection)
  - a URL without psycopg gives the clear error
  - `SEED_DEMO_DATA` defaults and overrides
  - `pretty_date` with a string, a `date` and a `datetime`
- New `tests/test_postgres.py`, skipped unless `TEST_DATABASE_URL` is set: register, duplicate email, add, edit, filter, delete, profile. It uses a unique email and deletes only that user afterwards, and never drops tables.

### 5. Documentation
- `CLAUDE.md`: `DATABASE_URL`, `SEED_DEMO_DATA`, the adapter, and the rules: no `row[0]` in app code, use `RETURNING id`, no literal `?` or `%` in SQL.
- Update the spec with the four corrections above.

## Files changed

`database/db.py`, `app.py`, `requirements.txt`, `tests/conftest.py`, `tests/test_db.py` (new), `tests/test_postgres.py` (new), `CLAUDE.md`, the spec, and `.claude/plan/` (new). No template or route changes.

## Verification

1. `python -m pytest`: all 119 existing tests and the new ones pass, with the Postgres file skipped.
2. Without `DATABASE_URL`, run `python app.py`, log in as the demo user and confirm the existing data is there.
3. **You** create a free Postgres database and put `DATABASE_URL=postgresql://...?sslmode=require` in `.env`. I won't read that file.
4. Run the app against Postgres: register, try the same email again, add, edit, filter and delete an expense, and check the totals and "Member since" on the profile.
5. Restart and confirm the data is still there and no demo user was created.
6. Remove `DATABASE_URL` and confirm the app returns to SQLite.

Steps 3–5 need your database. Until they're done, Postgres support is untested against a real server.

## Not included

Connection pooling (each request opens a new connection, which is slower with a remote database), deployment, CSRF tokens, and copying local data. Nothing is committed until you ask; suggested message: `feat(db): add optional PostgreSQL support via DATABASE_URL`.
