"""The main flows against a real PostgreSQL database.

Skipped unless TEST_DATABASE_URL is set. Creates the tables if they're missing,
then removes only the user it created.
"""

import os
import uuid
from datetime import datetime, timezone

import pytest

import database.db as db
from app import app as flask_app

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "").strip()

pytestmark = pytest.mark.skipif(
    not TEST_DATABASE_URL, reason="TEST_DATABASE_URL is not set"
)


@pytest.fixture
def app(monkeypatch):
    # Replaces the SQLite app fixture from conftest.py for this file.
    monkeypatch.setenv("DATABASE_URL", TEST_DATABASE_URL)
    db.init_db()
    flask_app.config.update(TESTING=True)
    yield flask_app


@pytest.fixture
def email(app):
    address = f"test-{uuid.uuid4().hex}@example.com"
    yield address
    conn = db.get_db()
    conn.execute("DELETE FROM users WHERE email = ?", (address,))  # expenses cascade
    conn.commit()
    conn.close()


def get_expenses(email):
    conn = db.get_db()
    rows = conn.execute(
        "SELECT e.id, e.amount, e.category, e.date, e.description FROM expenses e "
        "JOIN users u ON u.id = e.user_id WHERE u.email = ? ORDER BY e.id",
        (email,),
    ).fetchall()
    conn.close()
    return rows


def test_main_flows(client, register, email):
    assert register(email=email).status_code == 302

    # Profile with no expenses; created_at comes back as a datetime here.
    html = client.get("/profile").get_data(as_text=True)
    assert f"Member since {datetime.now(timezone.utc):%b %Y}" in html

    # Add
    for amount, category, day in [
        ("250.75", "Food", "2026-11-20"),
        ("1000", "Bills", "2026-11-10"),
    ]:
        response = client.post(
            "/expenses/add",
            data={"amount": amount, "category": category, "date": day, "description": ""},
        )
        assert response.status_code == 302
    food, bills = get_expenses(email)
    assert (food["amount"], food["date"], food["description"]) == (250.75, "2026-11-20", None)
    assert "₹1,250.75" in client.get("/profile").get_data(as_text=True)

    # Filter
    html = client.get("/expenses?category=Food&start=2026-11-15&end=2026-11-30").get_data(
        as_text=True
    )
    assert "₹250.75" in html
    assert "₹1,000.00" not in html

    # Edit
    client.post(
        f"/expenses/{food['id']}/edit",
        data={"amount": "300", "category": "Food", "date": "2026-11-21", "description": "Lunch"},
    )
    edited = get_expenses(email)[0]
    assert (edited["amount"], edited["date"], edited["description"]) == (
        300,
        "2026-11-21",
        "Lunch",
    )

    # Delete
    client.post(f"/expenses/{bills['id']}/delete")
    assert [row["id"] for row in get_expenses(email)] == [food["id"]]


def test_duplicate_email_and_login(client, register, email):
    register(email=email)
    client.get("/logout")

    html = register(email=email).get_data(as_text=True)
    assert "An account with this email already exists." in html

    response = client.post("/login", data={"email": email, "password": "password123"})
    assert response.status_code == 302
    assert response.headers["Location"].endswith("/profile")
