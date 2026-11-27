from fastapi import FastAPI
from sqlalchemy import text

from app.api import (
    auth,
    companies,
    feed,
    insights,
    jobs,
    linkedin,
    push,
    resumes,
    runs,
    schedules,
    settings,
)
from app.api.deps import DB
from app.config import get_settings
from app.local_guard import LocalGuardMiddleware

# API docs only when asked for (ENABLE_API_DOCS=true, set by the dev compose file).
_docs = get_settings().enable_api_docs
app = FastAPI(
    title="JobRadar API",
    version="0.1.0",
    docs_url="/docs" if _docs else None,
    redoc_url="/redoc" if _docs else None,
    openapi_url="/openapi.json" if _docs else None,
)

# Laptop mode (no login): only answer localhost and reject cross-site writes. No-op otherwise.
app.add_middleware(LocalGuardMiddleware)

app.include_router(auth.router)
app.include_router(schedules.router)
app.include_router(runs.router)
app.include_router(resumes.router)
app.include_router(settings.router)
app.include_router(companies.router)
app.include_router(jobs.router)
app.include_router(linkedin.router)
app.include_router(feed.router)
app.include_router(push.router)
app.include_router(insights.router)


@app.get("/api/health", tags=["health"])
def health(db: DB):
    db.execute(text("SELECT 1"))
    return {"status": "ok"}
