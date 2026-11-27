from datetime import timedelta

import pytest
from sqlalchemy import select

from app.agents.organizer import dedupe_hash, normalize_city, normalize_company, organize_board
from app.agents.sources.base import RawPosting
from app.db import SessionLocal, utcnow
from app.models import Company, Job


def posting(external_id: str, title: str = "Software Engineer", **kw) -> RawPosting:
    return RawPosting(
        source="greenhouse",
        external_id=external_id,
        company_name="Acme",
        title=title,
        location=kw.pop("location", "New York, NY"),
        description=kw.pop("description", "Build things."),
        **kw,
    )


@pytest.fixture
def company_id() -> int:
    with SessionLocal() as db:
        company = Company(
            name="Acme", ats="greenhouse", ats_token="acme", tier=2, discovered_via="seed",
            watch=False, enabled=True, consecutive_failures=0,
        )  # fmt: skip
        db.add(company)
        db.commit()
        return company.id


def poll(company_id: int, postings: list[RawPosting], minutes: int = 0):
    with SessionLocal() as db:
        company = db.get(Company, company_id)
        result = organize_board(db, company, postings, utcnow() + timedelta(minutes=minutes))
        db.commit()
        return result


def jobs() -> dict[str, Job]:
    with SessionLocal() as db:
        return {j.external_id: j for j in db.scalars(select(Job))}


def test_normalisation_for_dedupe():
    assert normalize_company("Acme, Inc.") == normalize_company("ACME") == "acme"
    assert normalize_company("Johnson & Johnson") == "johnson and johnson"
    assert normalize_city("San Francisco, CA • New York, NY") == "san francisco"
    assert normalize_city("Remote - US") == "remote"
    assert normalize_city(None) == ""
    assert dedupe_hash("Acme Inc", "Software Engineer!", "New York, NY") == dedupe_hash(
        "acme", "software  engineer", "New York"
    )
    assert dedupe_hash("Acme", "Software Engineer", "Boston") != dedupe_hash(
        "Acme", "Software Engineer", "New York"
    )


def test_insert_then_update_then_unchanged(company_id):
    assert poll(company_id, [posting("1"), posting("2", "Data Engineer")]).new == 2

    result = poll(company_id, [posting("1", description="New text"), posting("2", "Data Engineer")])
    assert (result.new, result.updated, result.unchanged) == (0, 1, 1)
    saved = jobs()
    assert len(saved) == 2  # upserted, not duplicated
    assert saved["1"].description == "New text"


def test_last_seen_at_moves_forward(company_id):
    poll(company_id, [posting("1")])
    first = jobs()["1"].last_seen_at
    poll(company_id, [posting("1")], minutes=30)
    assert jobs()["1"].last_seen_at > first


def test_job_missing_twice_is_deactivated_and_can_come_back(company_id):
    poll(company_id, [posting("1"), posting("2", "Data Engineer")])

    assert poll(company_id, [posting("1")]).deactivated == 0  # one miss could be a glitch
    assert jobs()["2"].active and jobs()["2"].missed_polls == 1

    assert poll(company_id, [posting("1")]).deactivated == 1
    assert not jobs()["2"].active

    result = poll(company_id, [posting("1"), posting("2", "Data Engineer")])
    assert result.updated == 1  # reactivated
    assert jobs()["2"].active and jobs()["2"].missed_polls == 0


def test_same_job_from_ats_and_linkedin_prefers_ats(company_id):
    with SessionLocal() as db:
        db.add(
            Job(
                source="linkedin_manual", external_id="999", company_name="Acme Inc.",
                title="Software Engineer", location="New York, New York",
                dedupe_hash=dedupe_hash("Acme Inc.", "Software Engineer", "New York, New York"),
                description="pasted",
            )
        )  # fmt: skip
        db.commit()

    poll(company_id, [posting("1")])

    saved = jobs()
    assert saved["1"].duplicate_of_id is None  # the Greenhouse copy is canonical
    assert saved["999"].duplicate_of_id == saved["1"].id
