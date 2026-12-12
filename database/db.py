# Step 1 — Database Setup
#   get_db()   — returns a database connection; rows are read by column name
#   init_db()  — creates all tables using CREATE TABLE IF NOT EXISTS
#   seed_db()  — inserts sample data for development
#
# The app uses PostgreSQL when DATABASE_URL is set, and a local SQLite file
# otherwise. To keep queries working in both:
#   - write ? placeholders, and never put a literal ? or % in the SQL text
#   - read columns by name (row["count"]), never by position (row[0])
#   - get new ids with INSERT ... RETURNING id, not cursor.lastrowid

import os
import sqlite3

from werkzeug.security import generate_password_hash

try:
    import psycopg
    from psycopg.rows import dict_row
except ImportError:  # only needed when DATABASE_URL is set
    psycopg = None

# Absolute path to expense_tracker.db in the project root, so the same file is
# used no matter which folder the app is started from.
DB_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "expense_tracker.db",
)

# What a broken constraint (e.g. a duplicate email) raises in either database.
# `except` accepts a tuple, so callers can write `except IntegrityError:`.
IntegrityError = (sqlite3.IntegrityError,)
if psycopg is not None:
    IntegrityError += (psycopg.IntegrityError,)


def get_database_url():
    """The PostgreSQL URL, or None to use SQLite.

    Read on every call, not at import: app.py loads .env after importing this.
    """
    return os.environ.get("DATABASE_URL", "").strip() or None


def using_postgres():
    return get_database_url() is not None


class PostgresConnection:
    """Gives a psycopg connection the sqlite3 methods this app uses."""

    def __init__(self, conn):
        self._conn = conn

    def execute(self, sql, params=()):
        return self._conn.execute(sql.replace("?", "%s"), params)

    def executemany(self, sql, rows):
        with self._conn.cursor() as cursor:
            cursor.executemany(sql.replace("?", "%s"), rows)

    def commit(self):
        self._conn.commit()

    def close(self):
        self._conn.close()


def get_db():
    """Open a new connection to PostgreSQL or SQLite. Callers must close it."""
    if using_postgres():
        if psycopg is None:
            raise RuntimeError(
                "DATABASE_URL is set, but the PostgreSQL driver could not be loaded. "
                "Run: python -m pip install -r requirements.txt"
            )
        return PostgresConnection(
            psycopg.connect(
                get_database_url(),
                row_factory=dict_row,  # rows are dicts: row["email"]
                connect_timeout=10,
                prepare_threshold=None,  # hosted connection poolers can break these
            )
        )

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row  # rows behave like dicts: row["email"]
    conn.execute("PRAGMA foreign_keys = ON")  # SQLite has these off by default
    return conn


# One statement per item. Keep the two schemas in step with each other.
SQLITE_SCHEMA = [
    """
    CREATE TABLE IF NOT EXISTS users (
        id            INTEGER PRIMARY KEY AUTOINCREMENT,
        name          TEXT    NOT NULL,
        email         TEXT    NOT NULL UNIQUE,
        password_hash TEXT    NOT NULL,
        created_at    TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS expenses (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        amount      REAL    NOT NULL CHECK (amount > 0),
        category    TEXT    NOT NULL,
        date        TEXT    NOT NULL,  -- 'YYYY-MM-DD'
        description TEXT,
        created_at  TEXT    NOT NULL DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_expenses_user_date
        ON expenses (user_id, date)
    """,
]

# created_at is stored in UTC, as SQLite's CURRENT_TIMESTAMP already is.
POSTGRES_SCHEMA = [
    """
    CREATE TABLE IF NOT EXISTS users (
        id            INTEGER   GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        name          TEXT      NOT NULL,
        email         TEXT      NOT NULL UNIQUE,
        password_hash TEXT      NOT NULL,
        created_at    TIMESTAMP NOT NULL DEFAULT (now() AT TIME ZONE 'utc')
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS expenses (
        id          INTEGER          GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        user_id     INTEGER          NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        amount      DOUBLE PRECISION NOT NULL CHECK (amount > 0),
        category    TEXT             NOT NULL,
        date        TEXT             NOT NULL,  -- 'YYYY-MM-DD'
        description TEXT,
        created_at  TIMESTAMP        NOT NULL DEFAULT (now() AT TIME ZONE 'utc')
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_expenses_user_date
        ON expenses (user_id, date)
    """,
]


def init_db():
    """Create all tables. Safe to run repeatedly."""
    conn = get_db()
    for statement in POSTGRES_SCHEMA if using_postgres() else SQLITE_SCHEMA:
        conn.execute(statement)
    conn.commit()
    conn.close()


def should_seed():
    """Whether to add demo data: SEED_DEMO_DATA=1 or 0, else only for SQLite.

    Off by default for PostgreSQL because the demo password is public.
    """
    setting = os.environ.get("SEED_DEMO_DATA", "").strip()
    if setting:
        return setting == "1"
    return not using_postgres()


def seed_db():
    """Insert a demo user and sample expenses. Does nothing if users already exist."""
    if not should_seed():
        return

    conn = get_db()

    if conn.execute("SELECT COUNT(*) AS count FROM users").fetchone()["count"] > 0:
        conn.close()
        return

    user_id = conn.execute(
        "INSERT INTO users (name, email, password_hash) VALUES (?, ?, ?) RETURNING id",
        ("Demo User", "demo@spendly.com", generate_password_hash("demo1234")),
    ).fetchone()["id"]

    sample_expenses = [
        (user_id, 450.00, "Food", "2026-11-01", "Groceries"),
        (user_id, 1200.00, "Transport", "2026-11-03", "Monthly metro pass"),
        (user_id, 799.00, "Entertainment", "2026-11-07", "Movie tickets"),
        (user_id, 2500.00, "Bills", "2026-11-10", "Electricity bill"),
        (user_id, 320.50, "Food", "2026-11-15", "Dinner with friends"),
        (user_id, 1599.00, "Shopping", "2026-11-20", "New headphones"),
    ]
    conn.executemany(
        "INSERT INTO expenses (user_id, amount, category, date, description) "
        "VALUES (?, ?, ?, ?, ?)",
        sample_expenses,
    )

    conn.commit()
    conn.close()
