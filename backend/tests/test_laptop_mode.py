"""Laptop mode (LOGIN_REQUIRED=false): no login, guarded by app/local_guard.py."""

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.local_guard import check_request
from app.main import app
from tests.conftest import EMAIL

LOCAL = "http://localhost"


@pytest.fixture
def laptop(monkeypatch) -> TestClient:
    monkeypatch.setattr(get_settings(), "login_required", False)
    return TestClient(app, base_url=LOCAL)


def test_no_login_needed_and_uses_the_existing_user(laptop):
    me = laptop.get("/api/auth/me").json()
    assert me["email"] == EMAIL  # the first user in the database
    assert me["login_required"] is False
    assert laptop.get("/api/schedules").status_code == 200


def test_creates_a_local_user_when_none_exists(laptop):
    from app.db import SessionLocal
    from app.models import User

    with SessionLocal() as db:
        db.query(User).delete()
        db.commit()
    assert laptop.get("/api/auth/me").json()["email"] == "me@localhost"


def test_writes_work_from_the_app_itself(laptop):
    r = laptop.post(
        "/api/schedules",
        json={"name": "Mornings", "cron": "0 9 * * 1-5"},
        headers={"Origin": LOCAL, "Sec-Fetch-Site": "same-origin"},
    )
    assert r.status_code == 201


def test_other_websites_cannot_write(laptop):
    r = laptop.post(
        "/api/runs",
        json={},
        headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"},
    )
    assert r.status_code == 403


def test_dns_rebinding_host_is_rejected(laptop):
    r = laptop.get("/api/auth/me", headers={"Host": "evil.example"})
    assert r.status_code == 403


def test_login_still_required_by_default(client):
    assert client.get("/api/auth/me").status_code == 401


@pytest.mark.parametrize(
    ("method", "host", "origin", "site", "blocked"),
    [
        ("GET", "localhost", None, None, False),
        ("GET", "127.0.0.1:80", None, None, False),
        ("GET", "[::1]:80", None, None, False),
        ("GET", "attacker.example", None, None, True),
        ("POST", "localhost", "http://localhost", "same-origin", False),
        ("POST", "localhost", None, None, False),  # curl / scripts on this laptop
        ("POST", "localhost", "https://evil.example", "cross-site", True),
        ("POST", "localhost", None, "cross-site", True),
        ("POST", "localhost", "null", None, True),  # sandboxed iframes, file:// pages
        ("GET", "localhost", "https://evil.example", "cross-site", False),  # can't read it
    ],
)
def test_check_request(method, host, origin, site, blocked):
    assert bool(check_request(method, host, origin, site)) is blocked
