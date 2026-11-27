import httpx
import pytest

from app.http.polite_fetch import RobotsDisallowed
from tests.fakes import FakeClock, Router, make_client

ROBOTS = "example.com/robots.txt"


def ok(_request):
    return httpx.Response(200, json={"ok": True})


def test_robots_disallow_blocks_the_request():
    router = Router({ROBOTS: httpx.Response(200, text="User-agent: *\nDisallow: /private/\n")})
    client = make_client(router)
    with pytest.raises(RobotsDisallowed):
        client.get("https://example.com/private/jobs")
    assert router.paths() == [ROBOTS]  # only robots.txt was fetched


def test_robots_is_cached_per_host():
    router = Router({"example.com/a": ok, "example.com/b": ok})
    client = make_client(router)
    client.get("https://example.com/a")
    client.get("https://example.com/b")
    assert router.paths().count(ROBOTS) == 1


def test_robots_server_error_means_disallow():
    router = Router({ROBOTS: httpx.Response(503), "example.com/a": ok})
    client = make_client(router, max_retries=1)
    with pytest.raises(RobotsDisallowed):
        client.get("https://example.com/a")


def test_unavailable_robots_is_retried_after_a_short_while():
    """A 429 on robots.txt blocks the host only briefly, not for the 24 h robots cache."""
    clock = FakeClock()
    allow_all = httpx.Response(200, text="User-agent: *\nAllow: /\n")
    replies = iter([httpx.Response(429), allow_all])
    router = Router({ROBOTS: lambda _r: next(replies), "example.com/a": ok})
    client = make_client(router, clock, max_retries=0)
    with pytest.raises(RobotsDisallowed):
        client.get("https://example.com/a")
    clock.now += 60  # still within the retry window: no new robots.txt request
    with pytest.raises(RobotsDisallowed):
        client.get("https://example.com/a")
    clock.now += 600
    assert client.get("https://example.com/a").status_code == 200
    assert router.paths().count(ROBOTS) == 2


def test_workday_tenants_share_one_rate_limit():
    clock = FakeClock()
    a, b = "acme.wd5.myworkdayjobs.com", "globex.wd1.myworkdayjobs.com"
    router = Router({f"{a}/x": ok, f"{b}/x": ok})
    client = make_client(router, clock, min_interval=2.0)
    client.get(f"https://{a}/x")  # robots.txt, wait, page
    client.get(f"https://{b}/x")  # another tenant: still waits its turn (robots, page)
    assert clock.sleeps == [2.0, 2.0, 2.0]
    assert router.paths().count(f"{b}/robots.txt") == 1  # robots.txt stays per tenant


def test_rate_limit_waits_between_requests_to_the_same_host():
    clock = FakeClock()
    router = Router({"example.com/a": ok, "other.org/a": ok})
    client = make_client(router, clock, min_interval=2.0)

    client.get("https://example.com/a")  # robots.txt, then the page: one wait between
    assert clock.sleeps == [2.0]
    client.get("https://other.org/a")  # a different host has its own limit (robots + page)
    assert clock.sleeps == [2.0, 2.0]
    clock.now += 5  # long enough ago: no wait
    client.get("https://example.com/a")
    assert clock.sleeps == [2.0, 2.0]


def test_crawl_delay_from_robots_is_respected():
    clock = FakeClock()
    router = Router(
        {ROBOTS: httpx.Response(200, text="User-agent: *\nCrawl-delay: 5\n"), "example.com/a": ok}
    )
    client = make_client(router, clock, min_interval=1.0)
    client.get("https://example.com/a")
    client.get("https://example.com/a")
    assert clock.sleeps[-1] == 5.0


def test_retries_429_using_retry_after_then_succeeds():
    replies = iter([httpx.Response(429, headers={"Retry-After": "7"}), httpx.Response(200)])
    clock = FakeClock()
    router = Router({"example.com/a": lambda _r: next(replies)})
    client = make_client(router, clock, min_interval=0)
    assert client.get("https://example.com/a").status_code == 200
    assert 7.0 in clock.sleeps


def test_gives_up_after_max_retries_on_5xx():
    clock = FakeClock()
    router = Router({"example.com/a": httpx.Response(500)})
    client = make_client(router, clock, min_interval=0, max_retries=2)
    with pytest.raises(httpx.HTTPStatusError):
        client.get("https://example.com/a")
    assert router.paths().count("example.com/a") == 3
    assert clock.sleeps == [1.0, 2.0]  # exponential backoff


def test_4xx_is_not_retried():
    router = Router()  # everything 404
    client = make_client(router, min_interval=0)
    with pytest.raises(httpx.HTTPStatusError):
        client.get("https://example.com/missing")
    assert router.paths().count("example.com/missing") == 1


def test_identifying_user_agent_is_sent():
    router = Router({"example.com/a": ok})
    make_client(router).get("https://example.com/a")
    assert router.requests[-1].headers["User-Agent"].startswith("JobRadar/")
