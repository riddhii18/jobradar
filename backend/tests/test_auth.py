from tests.conftest import EMAIL, PASSWORD


def test_health(client):
    assert client.get("/api/health").json() == {"status": "ok"}


def test_login_sets_httponly_cookie_and_me_works(client):
    r = client.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD})
    assert r.status_code == 200
    assert "httponly" in r.headers["set-cookie"].lower()
    assert client.get("/api/auth/me").json()["email"] == EMAIL


def test_email_is_case_insensitive(client):
    r = client.post("/api/auth/login", json={"email": EMAIL.upper(), "password": PASSWORD})
    assert r.status_code == 200


def test_wrong_password_rejected(client):
    r = client.post("/api/auth/login", json={"email": EMAIL, "password": "nope"})
    assert r.status_code == 401


def test_unknown_email_rejected(client):
    r = client.post("/api/auth/login", json={"email": "x@example.com", "password": PASSWORD})
    assert r.status_code == 401


def test_protected_routes_need_login(client):
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/schedules").status_code == 401
    assert client.post("/api/runs", json={}).status_code == 401


def test_logout_ends_session(auth_client):
    assert auth_client.post("/api/auth/logout").status_code == 204
    assert auth_client.get("/api/auth/me").status_code == 401


def test_api_docs_are_off_by_default(client):
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404


def test_five_failed_logins_block_the_ip(client):
    for _ in range(5):
        r = client.post("/api/auth/login", json={"email": EMAIL, "password": "nope"})
        assert r.status_code == 401
    # Blocked now, even with the right password.
    r = client.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD})
    assert r.status_code == 429
    assert int(r.headers["retry-after"]) > 0


def test_successful_login_resets_failures(client):
    for _ in range(4):
        client.post("/api/auth/login", json={"email": EMAIL, "password": "nope"})
    assert (
        client.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD}).status_code
        == 200
    )
    for _ in range(4):
        r = client.post("/api/auth/login", json={"email": EMAIL, "password": "nope"})
        assert r.status_code == 401


def test_limiter_window_expires():
    from app.ratelimit import LoginLimiter

    limiter = LoginLimiter(max_failures=2, window_seconds=60)
    limiter.record_failure("1.2.3.4", now=0)
    limiter.record_failure("1.2.3.4", now=10)
    assert limiter.retry_after("1.2.3.4", now=20) == 40  # oldest failure expires at 60
    assert limiter.retry_after("5.6.7.8", now=20) == 0  # other addresses aren't affected
    assert limiter.retry_after("1.2.3.4", now=61) == 0
