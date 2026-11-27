"""Test setup: a throwaway SQLite database and Celery tasks run inline (no Redis)."""

import os
import tempfile

_tmp = tempfile.mkdtemp()
os.environ["DATABASE_URL"] = f"sqlite:///{os.path.join(_tmp, 'test.db')}"
os.environ["CELERY_ALWAYS_EAGER"] = "true"
os.environ["COOKIE_SECURE"] = "false"
# LiteLLM calls load_dotenv() on import, which pulls the project's .env into os.environ
# (without overriding what's already set). Pin settings whose .env value would change
# behaviour, so tests don't depend on the developer's local .env.
os.environ["LOGIN_REQUIRED"] = "true"
os.environ["UPLOAD_DIR"] = os.path.join(_tmp, "uploads")
os.environ["LLM_MODEL"] = "gemini/gemini-3.1-flash-lite"
os.environ["LLM_FALLBACK_MODEL"] = "ollama/qwen2.5:3b"
os.environ["LLM_MONTHLY_BUDGET_USD"] = "1.0"
os.environ["LLM_MIN_INTERVAL_SECONDS"] = "0"
os.environ["GITHUB_NEWGRAD_ENABLED"] = "false"  # feed tests switch it on themselves

import json  # noqa: E402
from types import SimpleNamespace  # noqa: E402

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.agents import resume_reader  # noqa: E402
from app.db import SessionLocal, engine  # noqa: E402
from app.llm import adapter  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Base, User  # noqa: E402
from app.security import hash_password  # noqa: E402

EMAIL = "me@example.com"
PASSWORD = "correct-horse-battery"


class FakeLLM:
    """Stands in for litellm.completion. Queue replies: a str (the model's text) or an
    Exception (raised). `calls` records which model each request went to."""

    def __init__(self) -> None:
        self.replies: list[str | Exception] = []
        self.calls: list[str] = []

    def reply_json(self, data: dict) -> None:
        self.replies.append(json.dumps(data))

    def __call__(self, model: str, **kwargs):
        self.calls.append(model)
        if not self.replies:
            raise AssertionError("unexpected LLM call (no reply queued)")
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=reply))],
            usage=SimpleNamespace(prompt_tokens=1000, completion_tokens=500),
        )


@pytest.fixture(autouse=True)
def fake_llm(monkeypatch) -> FakeLLM:
    """No test ever reaches a real LLM API."""
    fake = FakeLLM()
    monkeypatch.setattr(adapter.litellm, "completion", fake)
    return fake


@pytest.fixture(autouse=True)
def fake_embed(monkeypatch):
    """No test downloads or runs the embedding model or the reranker."""
    from app import embeddings
    from app.agents.matcher import rerank
    from tests.fakes import fake_rerank, text_vector

    monkeypatch.setattr(resume_reader, "embed", lambda text: [0.1] * 384)
    monkeypatch.setattr(embeddings, "embed_many", lambda texts: [text_vector(t) for t in texts])

    def no_model():
        raise AssertionError("a test tried to load a real model")

    monkeypatch.setattr(embeddings, "_model", no_model)
    monkeypatch.setattr(rerank, "_model", no_model)
    monkeypatch.setattr(rerank, "score_pairs", fake_rerank)


@pytest.fixture(autouse=True)
def no_live_http(monkeypatch):
    """No test ever reaches the network: collectors get a client whose transport refuses."""
    import httpx

    from app.http import polite_fetch

    def refuse(request):
        raise AssertionError(f"live HTTP attempted: {request.url}")

    client = polite_fetch.PoliteClient(transport=httpx.MockTransport(refuse), max_retries=0)
    monkeypatch.setattr(polite_fetch, "get_client", lambda: client)


@pytest.fixture(autouse=True)
def fresh_db():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        db.add(User(email=EMAIL, password_hash=hash_password(PASSWORD)))
        db.commit()
    yield


@pytest.fixture(autouse=True)
def fresh_login_limiter():
    from app.api.auth import login_limiter

    login_limiter.clear()


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


@pytest.fixture
def auth_client(client: TestClient) -> TestClient:
    r = client.post("/api/auth/login", json={"email": EMAIL, "password": PASSWORD})
    assert r.status_code == 200
    return client
