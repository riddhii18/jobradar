"""LinkedIn Alert Reader: hand-made, anonymised alert emails and a fake mailbox (no IMAP)."""

from datetime import timedelta

from sqlalchemy import select

from app.agents import linkedin_alerts
from app.agents.linkedin_alerts import parse_alert_email, parse_alert_html, read_alerts
from app.config import get_settings
from app.db import SessionLocal, utcnow
from app.models import Job
from tests.fakes import FIXTURES

SENDERS = get_settings().alert_senders()


def raw(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


class FakeMailbox:
    """Stands in for ImapMailbox: {uid: raw email}, tracking what was marked seen."""

    def __init__(self, messages: dict[bytes, bytes]) -> None:
        self.messages = messages
        self.seen: set[bytes] = set()
        self.searched: list[str] = []

    def unseen_from(self, senders):
        self.searched = list(senders)
        return [uid for uid in self.messages if uid not in self.seen]

    def fetch(self, uid: bytes) -> bytes:
        return self.messages[uid]

    def mark_seen(self, uids):
        self.seen.update(uids)

    def close(self) -> None:
        pass


def test_parses_cards_with_one_line_and_two_line_layouts():
    jobs = parse_alert_email(raw("linkedin_alert_1.eml"), SENDERS)
    assert [(j.job_id, j.title, j.company, j.location) for j in jobs] == [
        ("4012345678", "Software Engineer, Backend", "Acme Robotics", "San Francisco, CA (Hybrid)"),
        ("4023456789", "Junior Data Engineer", "Globex Analytics", "Chicago, IL"),
        ("4034567890", "Machine Learning Engineer I", "Initech", "United States (Remote)"),
    ]
    assert "Easy Apply" in jobs[0].extras and "$140,000-$170,000 / year" in jobs[0].extras
    assert "full description isn't available" in jobs[0].snippet()


def test_slug_links_and_other_senders():
    jobs = parse_alert_email(raw("linkedin_alert_2.eml"), SENDERS)
    assert [(j.job_id, j.company, j.location) for j in jobs] == [
        ("4045678901", "Umbrella Health", "Boston, MA"),
        ("4012345678", "Acme Robotics", "San Francisco, CA (Hybrid)"),
    ]
    # Same email from someone not on the sender list: ignored.
    spoofed = raw("linkedin_alert_2.eml").replace(b"jobs-noreply@linkedin.com", b"x@evil.test")
    assert parse_alert_email(spoofed, SENDERS) == []


def test_html_without_job_links_yields_nothing():
    assert parse_alert_html("<p>Hello <a href='https://www.linkedin.com/feed'>feed</a></p>") == []


def test_read_alerts_saves_new_jobs_skips_known_and_marks_seen():
    box = FakeMailbox({b"1": raw("linkedin_alert_1.eml"), b"2": raw("linkedin_alert_2.eml")})
    with SessionLocal() as db:
        result = read_alerts(db, box, utcnow(), limit=50)
    assert result.as_dict() == {
        "emails": 2, "cards": 5, "new": 4, "known": 1, "deactivated": 0, "unreadable": 0,
    }  # fmt: skip
    assert box.seen == {b"1", b"2"}
    assert set(box.searched) == SENDERS
    with SessionLocal() as db:
        jobs = db.scalars(select(Job).where(Job.source == "linkedin_alert")).all()
        assert len(jobs) == 4
        acme = next(j for j in jobs if j.external_id == "4012345678")
        assert acme.snippet_only and acme.resolution == "pending"
        assert acme.apply_url == "https://www.linkedin.com/jobs/view/4012345678/"

    # Next run: nothing unseen, nothing new; the same email again would add nothing either.
    box.seen.clear()
    with SessionLocal() as db:
        again = read_alerts(db, box, utcnow(), limit=50)
    assert again.new == 0 and again.known == 5


def test_a_job_pasted_by_hand_is_not_duplicated():
    with SessionLocal() as db:
        db.add(
            Job(
                source="linkedin_manual", external_id="4012345678", dedupe_hash="x",
                company_name="Acme Robotics", title="Software Engineer, Backend", description="",
            )
        )  # fmt: skip
        db.commit()
        result = read_alerts(db, FakeMailbox({b"1": raw("linkedin_alert_1.eml")}), utcnow(), 50)
    assert result.new == 2 and result.known == 1


def test_unreadable_email_does_not_stop_the_others(monkeypatch):
    box = FakeMailbox({b"1": b"x", b"2": raw("linkedin_alert_2.eml")})
    original = linkedin_alerts.parse_alert_email

    def flaky(data, senders):
        if data == b"x":
            raise ValueError("broken MIME")
        return original(data, senders)

    monkeypatch.setattr(linkedin_alerts, "parse_alert_email", flaky)
    with SessionLocal() as db:
        result = read_alerts(db, box, utcnow(), 50)
    assert result.unreadable == 1 and result.new == 2 and box.seen == {b"1", b"2"}


def test_old_unmatched_alert_jobs_expire():
    now = utcnow()
    with SessionLocal() as db:
        read_alerts(db, FakeMailbox({b"1": raw("linkedin_alert_2.eml")}), now, 50)
        later = now + timedelta(days=31)
        result = read_alerts(db, FakeMailbox({}), later, 50)
    assert result.deactivated == 2


def test_run_includes_the_alert_reader_only_when_imap_is_configured(auth_client, monkeypatch):
    calls = []
    box = FakeMailbox({b"1": raw("linkedin_alert_2.eml")})
    monkeypatch.setattr(linkedin_alerts, "open_mailbox", lambda: calls.append(1) or box)
    auth_client.post("/api/runs", json={})
    assert calls == []  # not configured in tests

    settings = get_settings()
    monkeypatch.setattr(settings, "imap_host", "imap.gmail.com")
    monkeypatch.setattr(settings, "imap_user", "alerts@example.com")
    monkeypatch.setattr(settings, "imap_app_password", "app-password")
    auth_client.post("/api/runs", json={})
    run = auth_client.get("/api/runs").json()[0]
    assert calls == [1] and run["status"] == "succeeded"
    agents = auth_client.get(f"/api/runs/{run['id']}/agents").json()
    alerts = next(a for a in agents if a["agent"] == "linkedin_alerts")
    assert alerts["status"] == "succeeded" and alerts["items_out"] == 2
    resolver = next(a for a in agents if a["agent"] == "job_resolver")
    assert resolver["items_in"] == 2  # both new alert jobs were checked
