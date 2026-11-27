"""Job Resolver: LinkedIn jobs fuzzy-matched to the company's own ATS postings."""

import pytest
from sqlalchemy import select

from app.agents import resolver
from app.agents.organizer import dedupe_hash
from app.agents.resolver import locations_compatible, title_similarity
from app.db import SessionLocal
from app.models import Company, DiscoveryCandidate, Job


@pytest.mark.parametrize(
    ("a", "b", "same"),
    [
        ("Software Engineer, Backend", "Software Engineer - Backend", True),
        ("Backend Engineer", "Engineer, Backend", True),  # word order
        ("Software Engineer II", "Software Engineer 2", True),
        ("Machine Learning Engineer I", "Machine Learning Engineer", True),
        ("Software Engineer", "Senior Software Engineer", False),
        ("Data Engineer", "Data Analyst", False),
        ("Frontend Engineer", "Backend Engineer", False),
    ],
)
def test_title_threshold(a, b, same):
    assert (title_similarity(a, b) >= resolver.TITLE_THRESHOLD) is same


@pytest.mark.parametrize(
    ("linkedin", "ats", "ok"),
    [
        ("San Francisco, CA (Hybrid)", "San Francisco, CA", True),
        ("San Francisco, CA", "New York, NY • San Francisco, CA", True),
        ("United States (Remote)", "Remote - US", True),
        ("United States", "Austin, TX", True),  # too broad to rule anything out
        (None, "Austin, TX", True),
        ("Chicago, IL", "Austin, TX", False),
    ],
)
def test_locations(linkedin, ats, ok):
    assert locations_compatible(linkedin, ats) is ok


def add_job(db, source, ext, company, title, location, company_id=None, apply_url=None):
    job = Job(
        source=source, external_id=ext, company_name=company, title=title, location=location,
        company_id=company_id, apply_url=apply_url, description="",
        dedupe_hash=dedupe_hash(company, title, location),
        resolution="pending" if source.startswith("linkedin") else None,
    )  # fmt: skip
    db.add(job)
    db.flush()
    return job


def test_resolve_pending_matches_links_and_queues():
    with SessionLocal() as db:
        acme = Company(name="Acme Robotics, Inc.", ats="greenhouse", ats_token="acme")
        db.add(acme)
        db.flush()
        ats = add_job(db, "greenhouse", "g1", "Acme Robotics, Inc.", "Software Engineer - Backend",
                      "San Francisco, CA", acme.id)  # fmt: skip
        add_job(db, "greenhouse", "g2", "Acme Robotics, Inc.", "Senior Software Engineer",
                "San Francisco, CA", acme.id)  # fmt: skip
        li = add_job(db, "linkedin_alert", "1", "Acme Robotics", "Software Engineer, Backend",
                     "San Francisco, CA (Hybrid)")  # fmt: skip
        other_city = add_job(db, "linkedin_alert", "2", "Acme Robotics",
                             "Software Engineer, Backend", "Chicago, IL")  # fmt: skip
        # Company not in the registry, but a GitHub-list row links to its Lever board.
        add_job(db, "github_newgrad", "x", "Globex", "SWE", None,
                apply_url="https://jobs.lever.co/globex/abc-123")  # fmt: skip
        globex = add_job(db, "linkedin_alert", "3", "Globex", "Data Engineer", "Chicago, IL")
        db.commit()

        stats = resolver.resolve_pending(db)
        assert stats.as_dict() == {
            "checked": 3, "matched": 1, "linkedin_only": 2, "boards_queued": 1,
        }  # fmt: skip
        assert li.resolution == "matched" and li.resolved_job_id == ats.id
        assert li.company_id == acme.id
        assert other_city.resolution == "linkedin_only"
        assert globex.resolution == "linkedin_only"
        cand = db.scalar(select(DiscoveryCandidate))
        assert (cand.ats, cand.ats_token, cand.discovered_via) == ("lever", "globex", "linkedin")

        # Matched jobs aren't re-checked... until their ATS posting goes away.
        assert {j.id for j in resolver.jobs_to_check(db)} == {other_city.id, globex.id}
        ats.active = False
        db.commit()
        resolver.resolve_pending(db)
        assert li.resolution == "linkedin_only" and li.resolved_job_id is None


def test_feed_and_matcher_skip_resolved_copies(auth_client):
    with SessionLocal() as db:
        acme = Company(name="Acme", ats="greenhouse", ats_token="acme")
        db.add(acme)
        db.flush()
        add_job(db, "greenhouse", "g1", "Acme", "Backend Engineer", "Austin, TX", acme.id)
        li = add_job(db, "linkedin_manual", "1", "Acme", "Engineer, Backend", "Austin, TX")
        db.commit()
        resolver.resolve_pending(db)
        li_id = li.id
    jobs = auth_client.get("/api/jobs").json()["items"]
    assert [j["source"] for j in jobs] == ["greenhouse"]
    all_jobs = auth_client.get("/api/jobs?include_duplicates=true").json()["items"]
    li_out = next(j for j in all_jobs if j["id"] == li_id)
    assert li_out["resolution"] == "matched" and li_out["resolved_job_id"] is not None
