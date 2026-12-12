# Spec: PostgreSQL database integration

- **Branch:** `feature/database-integration`
- **Status:** Implemented; not yet checked against a real PostgreSQL server (section 7)
- **Date:** 2026-12-11

## 1. Goal

Let Spendly store its data in PostgreSQL when it is deployed, and keep SQLite for local development and tests.

- If the `DATABASE_URL` environment variable is set (for example in `.env`), the app connects to PostgreSQL.
- If it is not set, the app uses the local `expense_tracker.db` SQLite file, exactly as it does now.

**Why:** Free hosts such as Render and Railway wipe the server's disk on every redeploy or restart, which would delete the SQLite file and every user's data. A managed PostgreSQL database (Neon, Supabase, or Render Postgres) keeps the data on a separate server.

**Why PostgreSQL and not MongoDB:** The data is relational (`expenses.user_id` references `users.id`), and the app already uses SQL (`WHERE`, `GROUP BY`, `ORDER BY`, `LIMIT`/`OFFSET`). PostgreSQL needs only small changes. MongoDB would mean rewriting every query and losing foreign keys.

## 2. Non-goals

- No ORM (SQLAlchemy or similar). The project keeps plain SQL with `?` placeholders.
- No changes to routes, URLs, templates or features (apart from the small `pretty_date` fix in section 5.5).
- No deployment, production server or CSRF work. Those are separate to-dos.
- Tests do not need a PostgreSQL server to run.

## 3. Current state

The database code is in `database/db.py`:

- `DB_PATH` points to `expense_tracker.db` in the project root.
- `get_db()` returns a `sqlite3` connection with `row_factory = sqlite3.Row` and `PRAGMA foreign_keys = ON`.
- `init_db()` creates the tables with `executescript()`.
- `seed_db()` adds the demo user and sample expenses when `users` is empty.

`app.py` depends on these SQLite-specific behaviours:

| Behaviour | Where | Postgres difference |
|---|---|---|
| `?` placeholders | every query | psycopg uses `%s` |
| `cursor.lastrowid` | `register()` (line ~187), `seed_db()` | not supported; use `INSERT ... RETURNING id` |
| `sqlite3.IntegrityError` | `register()` (line ~180) | psycopg raises `psycopg.errors.UniqueViolation` |
| `fetchone()[0]` (access by position) | `list_expenses()` (line ~378), `seed_db()` | a dict row only supports access by name |
| `conn.execute(...)` on the connection | everywhere | psycopg also supports this, so no change |
| `executescript()` | `init_db()` | not available; run each statement separately |
| `INTEGER PRIMARY KEY AUTOINCREMENT` | schema | `INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY` |
| `created_at` is a `TEXT` string | `profile.html` via `pretty_date` | `TIMESTAMP` comes back as a `datetime` object |

Two things already work as they are:

- `load_dotenv()` runs at `app.py` line 13, after `database.db` is imported at line 11. So `db.py` must read `DATABASE_URL` inside `get_db()` when it is called, not at import time.
- `parse_expense_filters()` builds the `WHERE` clause from fixed fragments plus `?` params, and `COALESCE`, `SUM`, `GROUP BY`, `LIMIT ? OFFSET ?` are the same in both databases.

## 4. Design

### 4.1 Connection selection

In `database/db.py`:

```python
def get_database_url():
    return os.environ.get("DATABASE_URL", "").strip() or None


def using_postgres():
    return get_database_url() is not None
```

`get_db()` checks `using_postgres()` on every call:

- **SQLite:** unchanged (`sqlite3.connect(DB_PATH)`, `sqlite3.Row`, foreign keys on).
- **PostgreSQL:** `psycopg.connect(url, row_factory=dict_row)`, wrapped in a small `PostgresConnection` adapter (section 4.2).

Callers keep the same contract: `conn = get_db()`, `conn.execute(...)`, `conn.commit()`, `conn.close()`.

> **Node comparison:** this is like choosing between `better-sqlite3` and `pg` in a `db.js` module based on `process.env.DATABASE_URL`, and exporting the same `query()` function either way.

### 4.2 The Postgres adapter

A small class in `db.py` so `app.py` keeps writing `?`:

```python
class PostgresConnection:
    def __init__(self, conn):
        self._conn = conn

    def execute(self, sql, params=()):
        return self._conn.execute(sql.replace("?", "%s"), params)

    def executemany(self, sql, rows):
        with self._conn.cursor() as cur:
            cur.executemany(sql.replace("?", "%s"), rows)

    def commit(self):
        self._conn.commit()

    def close(self):
        self._conn.close()
```

Rules that keep the `?` to `%s` swap safe:

- SQL text never contains a literal `?` or `%`. Every value is passed as a parameter. (Today no query uses `LIKE '%...'` or a `?` inside a string literal.)
- If a `LIKE` search is ever added, the `%` goes in the parameter value, not in the SQL.

### 4.3 Shared error type

`db.py` exports one name for "unique constraint failed":

```python
IntegrityError = (sqlite3.IntegrityError,)
if psycopg is not None:  # the driver is optional
    IntegrityError += (psycopg.IntegrityError,)
```

`register()` changes `except sqlite3.IntegrityError:` to `except db.IntegrityError:`, and `app.py` no longer needs `import sqlite3`.

### 4.4 Inserted ids

Replace `cursor.lastrowid` with `RETURNING id`, which works in both databases (SQLite has supported it since 3.35, and Python on Windows ships a newer version):

```python
row = conn.execute(
    "INSERT INTO users (name, email, password_hash) VALUES (?, ?, ?) RETURNING id",
    (...),
).fetchone()
user_id = row["id"]
```

This applies to `register()` and `seed_db()`.

### 4.5 Row access by name only

Both `sqlite3.Row` and psycopg's `dict_row` support `row["name"]`, but only `sqlite3.Row` supports `row[0]`. Every `fetchone()[0]` gets an alias instead:

```sql
SELECT COUNT(*) AS count FROM expenses WHERE user_id = ?
```

and is read as `["count"]`. Places to change: `list_expenses()` (`all_count`) and `seed_db()` (the user count).

### 4.6 Schema

`init_db()` keeps one schema per database and runs each statement with `conn.execute()` (no `executescript()`).

PostgreSQL:

```sql
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name          TEXT      NOT NULL,
    email         TEXT      NOT NULL UNIQUE,
    password_hash TEXT      NOT NULL,
    created_at    TIMESTAMP NOT NULL DEFAULT (now() AT TIME ZONE 'utc')
);

CREATE TABLE IF NOT EXISTS expenses (
    id          INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id     INTEGER          NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    amount      DOUBLE PRECISION NOT NULL CHECK (amount > 0),
    category    TEXT             NOT NULL,
    date        TEXT             NOT NULL,  -- 'YYYY-MM-DD'
    description TEXT,
    created_at  TIMESTAMP        NOT NULL DEFAULT (now() AT TIME ZONE 'utc')
);

CREATE INDEX IF NOT EXISTS idx_expenses_user_date ON expenses (user_id, date);
```

Column type decisions:

- **`amount`: `DOUBLE PRECISION`.** It behaves the same as SQLite's `REAL` and comes back as a Python `float`, so the `inr` filter and `validate_expense_form()` need no changes. `NUMERIC(12, 2)` is more correct for money but returns `Decimal`, which would touch formatting and tests. That can be a later improvement.
- **`date`: stays `TEXT` (`YYYY-MM-DD`).** The filters compare it as a string (`date >= ?`), which sorts correctly for this format, and `pretty_date` already expects a string. Switching to `DATE` can also come later.
- **`created_at`: `TIMESTAMP`.** Postgres cannot use `CURRENT_TIMESTAMP` as a `TEXT` default cleanly, so this column changes type. The default is explicitly UTC, because SQLite's `CURRENT_TIMESTAMP` is UTC but Postgres uses the session time zone. See section 5.5.

Foreign keys are always enforced in PostgreSQL, so there's no `PRAGMA` equivalent.

### 4.7 Seeding

`seed_db()` runs the same way against PostgreSQL. It only inserts the demo user when `users` is empty. That's handy for a first deploy, but the demo account (`demo@spendly.com` / `demo1234`) would then exist in production.

**Decided:** a `SEED_DEMO_DATA` flag (`1`/`0`), on by default for SQLite and off for Postgres.

## 5. Changes by file

### 5.1 `requirements.txt`

Add `psycopg[binary]`, pinned to the version that gets installed (for example `psycopg[binary]==3.2.x`). The user installs it with:

```powershell
python -m pip install -r requirements.txt
```

### 5.2 `database/db.py`

- Add `get_database_url()`, `using_postgres()`, `PostgresConnection` and `IntegrityError`.
- `get_db()` branches on `using_postgres()`.
- `init_db()` picks the schema for the current database and runs statements one by one.
- `seed_db()` uses `COUNT(*) AS count` and `RETURNING id`.
- Import `psycopg` only inside the Postgres branch (or with a `try/except ImportError`) so SQLite-only setups still work without it installed.
- Update the "Step 1" header comment to mention PostgreSQL.

### 5.3 `app.py`

- `register()`: `RETURNING id` instead of `cursor.lastrowid`, and `except db.IntegrityError`.
- `list_expenses()`: `COUNT(*) AS count` and `["count"]` for `all_count`.
- Remove `import sqlite3` if nothing else uses it.
- No other query changes.

### 5.4 `tests/conftest.py`

Make sure tests always use SQLite, even when the developer's `.env` sets `DATABASE_URL`:

```python
os.environ["DATABASE_URL"] = ""  # above `from app import app`
```

This must be at the top of the file, not in a fixture: importing `app` runs `init_db()` and `seed_db()` immediately, before any fixture. `load_dotenv()` does not override variables that already exist, and `get_database_url()` treats an empty value as "not set".

### 5.5 `pretty_date` in `app.py`

Under Postgres, `user.created_at` is a `datetime`, not a string, so `value[:10]` raises a `TypeError`, which the filter catches, and the profile page would show the raw timestamp. Change the filter to accept both:

```python
if isinstance(value, date):  # datetime is a kind of date
    return value.strftime(fmt)
```

before the existing string parsing.

### 5.6 Documentation

- `CLAUDE.md`: describe `DATABASE_URL`, the adapter, the "no `row[0]`" and "use `RETURNING id`" rules, and `db.IntegrityError`.
- `.env` (the user edits it, not Claude): `DATABASE_URL=postgresql://user:password@host/dbname?sslmode=require`

## 6. Tests

New tests in `tests/test_db.py`:

- `get_db()` returns a SQLite connection when `DATABASE_URL` is unset or empty.
- `PostgresConnection.execute()` turns `?` into `%s` (tested with a fake connection, so no server is needed).
- Registering with a duplicate email still shows "An account with this email already exists." (already covered; it must keep passing).
- `pretty_date` handles a string, a `date` and a `datetime`.

`tests/test_postgres.py` covers the main flows against a real PostgreSQL database, and is skipped unless `TEST_DATABASE_URL` is set. The full suite can't run on Postgres, because many tests read rows by position (`fetchone()[0]`).

**Done when:** all 119 existing tests plus the new ones pass with `python -m pytest`, without a PostgreSQL server.

## 7. Manual check against PostgreSQL

1. Create a free database on Neon or Supabase and copy its connection URL.
2. Put it in `.env` as `DATABASE_URL=...`.
3. Run `python app.py`. The tables are created and the demo data is seeded (if enabled).
4. Register, log in, add, edit, filter and delete expenses, and check the profile totals.
5. Restart the app and confirm the data is still there.
6. Remove `DATABASE_URL` from `.env` and confirm the app goes back to the local SQLite file.

## 8. Existing local data (optional)

Existing rows in `expense_tracker.db` are **not** copied automatically. If they need to move, a one-off script `scripts/copy_sqlite_to_postgres.py` can read `users` and `expenses` from SQLite and insert them into PostgreSQL in id order. It would use `OVERRIDING SYSTEM VALUE` to keep the ids, then reset the identity sequences. This only matters if the local data is worth keeping. The demo data can simply be seeded again.

## 9. Order of work

1. `db.py`: adapter, `IntegrityError`, URL helpers (SQLite behaviour unchanged).
2. `app.py` and `seed_db()`: `RETURNING id`, named `COUNT(*)`, `db.IntegrityError`, `pretty_date`.
3. Run tests (still SQLite only); all 119 must pass.
4. Postgres schema in `init_db()`, `psycopg` in `requirements.txt`.
5. `conftest.py` change and new `tests/test_db.py`.
6. Manual check against a real PostgreSQL database (section 7).
7. Update `CLAUDE.md`.
8. Commit, for example `feat(db): add optional PostgreSQL support via DATABASE_URL`.

## 10. Decisions

1. Demo data in PostgreSQL: off unless `SEED_DEMO_DATA=1`.
2. Provider (Neon, Supabase or Render Postgres): still open; it doesn't change the code.
3. Existing local data: not copied; PostgreSQL starts fresh.
4. `NUMERIC(12, 2)` for `amount` and `DATE` for `date`: later.
