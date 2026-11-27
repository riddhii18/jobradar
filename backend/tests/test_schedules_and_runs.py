from datetime import timedelta

from app.db import SessionLocal, utcnow
from app.models import AgentRun, Run, Schedule
from app.worker import tick


def test_schedule_crud(auth_client):
    r = auth_client.post("/api/schedules", json={"name": "Mornings", "cron": "0 8 * * *"})
    assert r.status_code == 201
    sid = r.json()["id"]

    r = auth_client.patch(f"/api/schedules/{sid}", json={"enabled": False})
    assert r.json()["enabled"] is False

    assert len(auth_client.get("/api/schedules").json()) == 1
    assert auth_client.delete(f"/api/schedules/{sid}").status_code == 204
    assert auth_client.get("/api/schedules").json() == []


def test_invalid_cron_and_timezone_rejected(auth_client):
    bad_cron = auth_client.post("/api/schedules", json={"name": "x", "cron": "every day"})
    assert bad_cron.status_code == 422
    bad_tz = auth_client.post(
        "/api/schedules", json={"name": "x", "cron": "0 8 * * *", "timezone": "Mars/Base"}
    )
    assert bad_tz.status_code == 422


def test_preview_returns_next_times(auth_client):
    r = auth_client.get("/api/schedules/preview", params={"cron": "0 8,18 * * *", "count": 3})
    assert r.status_code == 200
    assert len(r.json()) == 3


def test_run_now_executes_a_run(auth_client):
    r = auth_client.post("/api/runs", json={"scope": "all"})
    assert r.status_code == 202
    assert r.json()["trigger"] == "manual"
    # Tests run Celery tasks inline, so the run has already finished.
    runs = auth_client.get("/api/runs").json()
    assert runs[0]["status"] == "succeeded"


def test_agent_runs_list_failures_first(auth_client):
    with SessionLocal() as db:
        run = Run(trigger="manual", scope="all", status="succeeded", stats={})
        db.add(run)
        db.flush()
        db.add(AgentRun(run_id=run.id, agent="greenhouse", target="ok-co", status="succeeded"))
        db.add(
            AgentRun(run_id=run.id, agent="lever", target="bad-co", status="failed", error="404")
        )
        db.commit()
        run_id = run.id
    rows = auth_client.get(f"/api/runs/{run_id}/agents").json()
    assert [r["target"] for r in rows] == ["bad-co", "ok-co"]
    failed = auth_client.get(f"/api/runs/{run_id}/agents?status=failed").json()
    assert [r["error"] for r in failed] == ["404"]
    assert auth_client.get("/api/runs/999/agents").status_code == 404


def _add_schedule(last_run_minutes_ago: int, enabled: bool = True) -> int:
    with SessionLocal() as db:
        s = Schedule(
            name="every minute",
            cron="* * * * *",
            timezone="UTC",
            scope="all",
            enabled=enabled,
            last_run_at=utcnow() - timedelta(minutes=last_run_minutes_ago),
        )
        db.add(s)
        db.commit()
        return s.id


def test_tick_starts_due_schedules_only():
    due = _add_schedule(last_run_minutes_ago=2)
    _add_schedule(last_run_minutes_ago=2, enabled=False)

    run_ids = tick()

    assert len(run_ids) == 1
    with SessionLocal() as db:
        run = db.get(Run, run_ids[0])
        assert run.schedule_id == due
        assert run.status == "succeeded"
    # Immediately ticking again starts nothing: last_run_at was just updated.
    assert tick() == []


def test_tick_skips_schedule_with_active_run():
    sid = _add_schedule(last_run_minutes_ago=2)
    with SessionLocal() as db:
        db.add(Run(schedule_id=sid, trigger="schedule", scope="all", status="running", stats={}))
        db.commit()
    assert tick() == []
