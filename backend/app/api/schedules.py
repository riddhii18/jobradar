from datetime import datetime
from zoneinfo import ZoneInfo

from croniter import croniter
from fastapi import APIRouter, HTTPException, Query, status

from app.api.deps import DB, CurrentUser
from app.db import utcnow
from app.models import Schedule
from app.schemas import ScheduleIn, ScheduleOut, ScheduleUpdate

router = APIRouter(prefix="/api/schedules", tags=["schedules"])


@router.get("", response_model=list[ScheduleOut])
def list_schedules(db: DB, _: CurrentUser):
    return db.query(Schedule).order_by(Schedule.id).all()


@router.post("", response_model=ScheduleOut, status_code=status.HTTP_201_CREATED)
def create_schedule(body: ScheduleIn, db: DB, _: CurrentUser):
    # last_run_at = now, so a new schedule waits for its next cron time instead of firing at once.
    schedule = Schedule(**body.model_dump(), last_run_at=utcnow())
    db.add(schedule)
    db.commit()
    return schedule


@router.patch("/{schedule_id}", response_model=ScheduleOut)
def update_schedule(schedule_id: int, body: ScheduleUpdate, db: DB, _: CurrentUser):
    schedule = db.get(Schedule, schedule_id)
    if schedule is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Schedule not found")
    changes = body.model_dump(exclude_unset=True)
    for field, value in changes.items():
        setattr(schedule, field, value)
    if "cron" in changes or "timezone" in changes:
        schedule.last_run_at = utcnow()  # count the new timing from now
    db.commit()
    return schedule


@router.delete("/{schedule_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_schedule(schedule_id: int, db: DB, _: CurrentUser):
    schedule = db.get(Schedule, schedule_id)
    if schedule is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Schedule not found")
    db.delete(schedule)
    db.commit()


@router.get("/preview", response_model=list[datetime])
def preview(
    _: CurrentUser,
    cron: str = Query(...),
    tz: str = Query("America/New_York"),
    count: int = Query(5, ge=1, le=20),
):
    """Next N run times for a cron expression, so the UI can show 'Next runs: …'."""
    body = ScheduleIn(name="preview", cron=cron, timezone=tz)  # reuses the validators
    it = croniter(body.cron, utcnow().astimezone(ZoneInfo(body.timezone)))
    return [it.get_next(datetime) for _ in range(count)]
