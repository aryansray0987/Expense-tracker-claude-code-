"""Database selection and the PostgreSQL adapter. No PostgreSQL server needed."""

import sqlite3
from datetime import date, datetime

import pytest

import database.db as db
from app import pretty_date

FAKE_URL = "postgresql://user:secret@localhost/spendly"


@pytest.mark.parametrize("url", [None, "", "   "])
def test_sqlite_is_used_without_a_database_url(app, monkeypatch, url):
    if url is None:
        monkeypatch.delenv("DATABASE_URL")
    else:
        monkeypatch.setenv("DATABASE_URL", url)

    conn = db.get_db()

    assert isinstance(conn, sqlite3.Connection)
    conn.close()


def test_missing_driver_gives_a_clear_error(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", FAKE_URL)
    monkeypatch.setattr(db, "psycopg", None)

    with pytest.raises(RuntimeError, match="pip install") as error:
        db.get_db()

    assert "secret" not in str(error.value)


class FakeCursor:
    def __init__(self, calls):
        self.calls = calls

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def executemany(self, sql, rows):
        self.calls.append((sql, rows))


class FakeConnection:
    def __init__(self):
        self.calls = []

    def execute(self, sql, params):
        self.calls.append((sql, params))

    def cursor(self):
        return FakeCursor(self.calls)


def test_adapter_converts_placeholders():
    fake = FakeConnection()
    conn = db.PostgresConnection(fake)

    conn.execute("SELECT id FROM users WHERE id = ? AND email = ?", (1, "why?"))
    conn.executemany("INSERT INTO t VALUES (?, ?)", [(1, 2), (3, 4)])

    assert fake.calls == [
        ("SELECT id FROM users WHERE id = %s AND email = %s", (1, "why?")),
        ("INSERT INTO t VALUES (%s, %s)", [(1, 2), (3, 4)]),
    ]


@pytest.mark.parametrize(
    "url, setting, expected",
    [
        ("", "", True),
        ("", "0", False),
        (FAKE_URL, "", False),
        (FAKE_URL, "1", True),
    ],
)
def test_demo_data_setting(monkeypatch, url, setting, expected):
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("SEED_DEMO_DATA", setting)

    assert db.should_seed() is expected


def test_seed_adds_demo_data_only_once(app, monkeypatch):
    monkeypatch.setenv("SEED_DEMO_DATA", "1")

    db.seed_db()
    db.seed_db()

    conn = db.get_db()
    users = conn.execute("SELECT COUNT(*) AS count FROM users").fetchone()["count"]
    expenses = conn.execute("SELECT COUNT(*) AS count FROM expenses").fetchone()["count"]
    conn.close()
    assert (users, expenses) == (1, 6)


@pytest.mark.parametrize(
    "value",
    ["2026-11-01", "2026-11-01 10:00:00", date(2026, 11, 1), datetime(2026, 11, 1, 10)],
)
def test_pretty_date_accepts_strings_and_dates(value):
    assert pretty_date(value) == "01 Nov 2026"
    assert pretty_date(value, "%b %Y") == "Nov 2026"
