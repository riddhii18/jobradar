from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status

from app.api.deps import DB, CurrentUser
from app.models import AgentRun, Run
from app.schemas import AgentRunOut, RunNowIn, RunOut

router = APIRouter(prefix="/api/runs", tags=["runs"])


@router.get("", response_model=list[RunOut])
def list_runs(db: DB, _: CurrentUser, limit: int = 50):
    return db.query(Run).order_by(Run.id.desc()).limit(min(limit, 200)).all()


@router.post("", response_model=RunOut, status_code=status.HTTP_202_ACCEPTED)
def run_now(body: RunNowIn, db: DB, _: CurrentUser):
    """The 'Run now' button: queue a run immediately, outside any schedule."""
    from app.worker import enqueue_run  # imported here to keep the API importable without Celery

    run = Run(trigger="manual", scope=body.scope, status="queued", stats={})
    db.add(run)
    db.commit()
    enqueue_run(run.id)
    db.refresh(run)
    return run


@router.get("/{run_id}/agents", response_model=list[AgentRunOut])
def list_agent_runs(
    run_id: int,
    db: DB,
    _: CurrentUser,
    status_: Annotated[str | None, Query(alias="status")] = None,
):
    """The agent tasks of one run, failures first. `?status=failed` shows only failures."""
    if db.get(Run, run_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Run not found")
    query = db.query(AgentRun).filter(AgentRun.run_id == run_id)
    if status_:
        query = query.filter(AgentRun.status == status_)
    failed_first = (AgentRun.status != "failed", AgentRun.id)
    return query.order_by(*failed_first).limit(500).all()
