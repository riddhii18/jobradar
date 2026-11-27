"""Test doubles for HTTP: a fake clock and a routing mock transport (no live HTTP ever)."""

import hashlib
import json
import math
import re
from collections.abc import Callable
from pathlib import Path

import httpx

from app.http.polite_fetch import PoliteClient

FIXTURES = Path(__file__).parent / "fixtures"


def fixture(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class FakeClock:
    """time.monotonic + time.sleep stand-ins: sleeping just moves the clock forward."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


Handler = Callable[[httpx.Request], httpx.Response]


class Router:
    """httpx transport handler: maps 'host/path' (no query) to a response or a handler.

    robots.txt answers 404 (= allow everything) unless a route says otherwise.
    """

    def __init__(self, routes: dict[str, httpx.Response | Handler] | None = None) -> None:
        self.routes = routes or {}
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        key = f"{request.url.host}{request.url.path}"
        route = self.routes.get(key)
        if route is None:
            return httpx.Response(404, text="not found")
        return route(request) if callable(route) else route

    def paths(self) -> list[str]:
        return [f"{r.url.host}{r.url.path}" for r in self.requests]


def make_client(router: Router, clock: FakeClock | None = None, **kwargs) -> PoliteClient:
    clock = clock or FakeClock()
    return PoliteClient(
        transport=httpx.MockTransport(router), clock=clock, sleep=clock.sleep, **kwargs
    )


GREENHOUSE_FIGMA = "boards-api.greenhouse.io/v1/boards/figma/jobs"
LEVER_PALANTIR = "api.lever.co/v0/postings/palantir"


def board_routes() -> dict[str, httpx.Response]:
    """The two recorded boards, as served by the real APIs."""
    return {
        GREENHOUSE_FIGMA: httpx.Response(200, json=fixture("greenhouse_figma.json")),
        LEVER_PALANTIR: httpx.Response(200, json=fixture("lever_palantir.json")),
    }


# ---------- fake models (no test downloads or runs a real model) ----------


def text_vector(text: str, dim: int = 384) -> list[float]:
    """Bag-of-words embedding: each word adds 1 to a hashed dimension, then normalise.
    Texts sharing words get a higher cosine, which is all the matching tests need."""
    v = [0.0] * dim
    for word in re.findall(r"[a-z0-9+#]+", text.lower()):
        v[int(hashlib.md5(word.encode()).hexdigest(), 16) % dim] += 1.0
    norm = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / norm for x in v]


def fake_rerank(query: str, docs: list[str]) -> list[float]:
    """Cross-encoder stand-in: cosine of the bag-of-words vectors, 0-100."""
    q = text_vector(query)
    return [100 * sum(a * b for a, b in zip(q, text_vector(d), strict=True)) for d in docs]
