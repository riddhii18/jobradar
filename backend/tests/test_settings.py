from tests.files import RESUME_LINES, SAMPLE_PROFILE, make_pdf


def test_defaults(auth_client):
    body = auth_client.get("/api/settings").json()
    assert body["mode"] == "balanced"
    assert body["deal_breakers"]["level"] == {"stretch_years": 2, "strictness": "hard"}
    assert body["deal_breakers"]["job_types"]["allowed"] == ["full_time"]
    assert body["deal_breakers"]["sponsorship"]["keep_unspecified"] is True
    assert body["weights"] == {"ai": 0.5, "retrieval": 0.3, "freshness": 0.1, "taste": 0.1}
    assert body["user_edited"] is False


def test_update_mode_and_rules(auth_client):
    rules = auth_client.get("/api/settings").json()["deal_breakers"]
    rules["exclusions"]["companies"] = ["Evil Corp"]
    rules["location"]["strictness"] = "hard"
    r = auth_client.patch("/api/settings", json={"mode": "explore", "deal_breakers": rules})
    assert r.status_code == 200
    body = auth_client.get("/api/settings").json()
    assert body["mode"] == "explore"
    assert body["deal_breakers"]["exclusions"]["companies"] == ["Evil Corp"]
    assert body["deal_breakers"]["location"]["strictness"] == "hard"
    assert body["user_edited"] is True


def test_invalid_settings_rejected(auth_client):
    assert auth_client.patch("/api/settings", json={"mode": "yolo"}).status_code == 422
    bad_weights = {"ai": 0.9, "retrieval": 0.3, "freshness": 0.1, "taste": 0.1}
    assert auth_client.patch("/api/settings", json={"weights": bad_weights}).status_code == 422
    no_work_mode = {"location": {"remote_ok": False, "hybrid_ok": False, "onsite_ok": False}}
    r = auth_client.patch("/api/settings", json={"deal_breakers": no_work_mode})
    assert r.status_code == 422
    bad_strictness = {"level": {"stretch_years": 2, "strictness": "maybe"}}
    r = auth_client.patch("/api/settings", json={"deal_breakers": bad_strictness})
    assert r.status_code == 422


def test_new_resume_does_not_overwrite_edited_settings(auth_client, fake_llm):
    auth_client.patch("/api/settings", json={"mode": "focused"})
    fake_llm.reply_json({**SAMPLE_PROFILE, "needs_sponsorship": True})
    auth_client.post("/api/resumes", files={"file": ("r.pdf", make_pdf(RESUME_LINES))})
    rules = auth_client.get("/api/settings").json()["deal_breakers"]
    assert rules["location"]["locations"] == []  # user's saved settings kept
    assert rules["sponsorship"]["needs_sponsorship"] is False


def test_settings_require_login(client):
    assert client.get("/api/settings").status_code == 401
