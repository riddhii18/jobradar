"""Deal-breaker rules on labelled titles and descriptions."""

import pytest

from app.agents.matcher.filters import (
    SOFT_PENALTY,
    JobFacts,
    check,
    job_type,
    required_years,
    sponsorship,
    title_years,
)
from app.schemas import DealBreakers

NEW_GRAD_YEARS = 0.2  # like the sample resume: one internship


def run(job: JobFacts, rules: DealBreakers | None = None, mode="balanced", years=NEW_GRAD_YEARS):
    return check(job, rules or DealBreakers(), mode, years)


# ---------- level ----------


@pytest.mark.parametrize(
    ("description", "years"),
    [
        ("5+ years of professional experience building APIs", 5),
        ("3-5 years of experience with Python", 3),
        ("3 to 5 yrs experience", 3),
        ("Minimum of 4 years of industry experience", 4),
        ("five or more years of experience", 5),
        ("2+ years experience in backend.\n- 7+ years experience preferred", 2),
        ("We have been building software for 25 years of experience", None),  # > 20 ignored
        ("Our company is 10 years old", None),  # not about experience
        ("Bachelor's degree in CS", None),
    ],
)
def test_required_years(description, years):
    assert required_years(description) == years


@pytest.mark.parametrize(
    ("title", "years"),
    [
        ("Software Engineer II", 2),
        ("Software Engineer III", 4),  # III is not read as II
        ("Software Engineer IV", 6),
        ("Senior Software Engineer", 5),
        ("Sr. Backend Engineer", 5),
        ("New Grad Software Engineer", 0),
        ("Software Engineer", None),
        ("Engineer, AI Infrastructure", None),  # "AI" is not a level
    ],
)
def test_title_years(title, years):
    assert title_years(title) == years


@pytest.mark.parametrize(
    "title",
    [
        "Staff Software Engineer",
        "Principal Engineer",
        "Director of Engineering",
        "VP, Engineering",
        "Head of Data",
    ],
)
def test_clearly_senior_titles_are_hidden(title):
    result = run(JobFacts(title=title))
    assert result.hidden
    assert "senior title" in result.reason


@pytest.mark.parametrize(
    ("title", "description", "hidden", "stretch"),
    [
        ("New Grad Software Engineer", "Python, SQL", False, False),
        ("Software Engineer", "0-2 years of experience", False, False),
        ("Software Engineer II", "", False, True),  # 2 years: within +2 stretch
        ("Software Engineer", "3-5 years of experience", False, True),  # 3 < 0.2 + 2 + 1
        ("Software Engineer III", "", True, False),  # 4 years
        ("Senior Software Engineer", "", True, False),
        ("Software Engineer", "5+ years of professional experience", True, False),
    ],
)
def test_level_for_a_new_grad(title, description, hidden, stretch):
    result = run(JobFacts(title=title, description=description))
    assert (result.hidden, result.stretch) == (hidden, stretch), result.reason


def test_level_depends_on_mode_and_real_experience():
    two_years = JobFacts(title="Software Engineer", description="2+ years of experience")
    assert run(two_years, mode="focused").hidden  # focused: no stretch
    assert not run(two_years, mode="balanced").hidden
    three = JobFacts(title="Software Engineer", description="3+ years of experience")
    assert run(three, mode="explore").stretch and not run(three, mode="explore").hidden
    senior = JobFacts(title="Senior Software Engineer")
    assert run(senior, years=3).stretch and not run(senior, years=3).hidden


def test_soft_level_rule_lowers_score_instead():
    rules = DealBreakers()
    rules.level.strictness = "soft"
    result = run(JobFacts(title="Staff Engineer"), rules)
    assert not result.hidden and result.penalty == SOFT_PENALTY
    assert result.reason.startswith("soft: senior title")


# ---------- job type ----------


@pytest.mark.parametrize(
    ("employment_type", "title", "kind"),
    [
        ("Full-time", "Software Engineer", "full_time"),
        ("FullTime", "Software Engineer", "full_time"),
        ("Intern", "Software Engineer", "internship"),
        (None, "Software Engineering Intern, Summer 2027", "internship"),
        ("Contract", "Data Engineer", "contract"),
        ("Part-time", "Tutor", "part_time"),
        (None, "Software Engineer", None),
    ],
)
def test_job_type(employment_type, title, kind):
    assert job_type(employment_type, title) == kind


def test_only_full_time_by_default():
    assert run(JobFacts(title="Software Engineer Intern")).hidden
    assert run(JobFacts(title="Engineer", employment_type="Contract")).hidden
    assert not run(JobFacts(title="Engineer", employment_type="Full-time")).hidden
    assert not run(JobFacts(title="Engineer")).hidden  # not stated: kept


# ---------- location and work mode (soft by default) ----------


def test_location_rule():
    rules = DealBreakers()
    rules.location.locations = ["Seattle, WA"]
    assert run(JobFacts(title="SWE", location="Seattle, WA"), rules).penalty == 0
    far = run(JobFacts(title="SWE", location="New York, NY"), rules)
    assert not far.hidden and far.penalty == SOFT_PENALTY and "New York" in far.reason
    assert run(JobFacts(title="SWE", location="Remote - US"), rules).penalty == 0
    assert run(JobFacts(title="SWE", location=None), rules).penalty == 0  # unknown: kept


def test_work_mode_rule():
    rules = DealBreakers()
    rules.location.onsite_ok = False
    rules.location.strictness = "hard"
    assert run(JobFacts(title="SWE", location="Austin, TX"), rules).hidden
    assert not run(JobFacts(title="SWE", location="Austin, TX", remote=True), rules).hidden
    assert not run(JobFacts(title="SWE", location="Austin, TX (Hybrid)"), rules).hidden


# ---------- visa sponsorship ----------


@pytest.mark.parametrize(
    ("text", "status"),
    [
        ("We are unable to sponsor visas for this role.", "not_offered"),
        ("We do not offer visa sponsorship.", "not_offered"),
        ("Candidates must be authorized to work in the US without sponsorship.", "not_offered"),
        ("This role is open to US citizens only.", "not_offered"),
        ("Applicants must be a U.S. citizen.", "not_offered"),
        ("Visa sponsorship is available.", "offered"),
        ("We sponsor H-1B visas.", "offered"),
        ("Great benefits and a fun team.", "unknown"),
    ],
)
def test_sponsorship_detection(text, status):
    assert sponsorship(text) == status


def test_sponsorship_rule_only_when_i_need_it():
    no_sponsor = JobFacts(title="SWE", description="We are unable to sponsor visas.")
    silent = JobFacts(title="SWE", description="Python and SQL.")
    assert not run(no_sponsor).hidden  # default: I don't need sponsorship
    rules = DealBreakers()
    rules.sponsorship.needs_sponsorship = True
    assert run(no_sponsor, rules).hidden
    assert not run(silent, rules).hidden  # unspecified is kept by default
    rules.sponsorship.keep_unspecified = False
    assert "not mentioned" in run(silent, rules).reason


# ---------- exclusions ----------


def test_excluded_companies_and_keywords():
    rules = DealBreakers()
    rules.exclusions.companies = ["Acme Inc."]
    rules.exclusions.keywords = ["crypto"]
    assert run(JobFacts(title="SWE", company_name="ACME"), rules).hidden
    assert run(JobFacts(title="SWE", description="Build our crypto exchange"), rules).hidden
    assert not run(JobFacts(title="SWE", description="Applied cryptography team"), rules).hidden
    assert not run(JobFacts(title="SWE", company_name="Acme Labs"), rules).hidden


def test_every_hide_keeps_its_reason():
    result = run(JobFacts(title="Staff Engineer Intern", employment_type="Intern"))
    assert result.hidden
    assert "senior title" in result.reason and "job type internship" in result.reason
