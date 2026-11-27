"""ATS URL detection for the M7 vendors (Greenhouse/Lever cases are in test_companies_jobs_api)."""

import pytest

from app.ats import board_url, detect_ats, workday_parts


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://jobs.ashbyhq.com/ramp/34413f8d-26bf/application?embed=true", ("ashby", "ramp")),
        ("https://jobs.ashbyhq.com/Scout-AI", ("ashby", "scout-ai")),
        (
            "https://nvidia.wd5.myworkdayjobs.com/en-US/NVIDIAExternalCareerSite/job/US-CA/X_JR1",
            ("workday", "nvidia.wd5/nvidiaexternalcareersite"),
        ),
        (
            "https://sonos.wd1.myworkdayjobs.com/Sonos/job/Boston-MA/Y_R2912",
            ("workday", "sonos.wd1/sonos"),
        ),
        (
            "https://acme.wd3.myworkdayjobs.com/wday/cxs/acme/Careers/jobs",
            ("workday", "acme.wd3/careers"),
        ),
        (
            "https://acme.wd12.myworkdaysite.com/recruiting/acme/External/job/1",
            ("workday", "acme.wd12/external"),
        ),
        ("https://acme.wd5.myworkdayjobs.com/", None),  # no career site in the URL
        (
            "https://jobs.smartrecruiters.com/AcmeCorp/744000012345-backend",
            ("smartrecruiters", "AcmeCorp"),
        ),
        ("https://careers.smartrecruiters.com/Visa1", ("smartrecruiters", "Visa1")),
        ("https://apply.workable.com/huggingface/j/81B46579FE/", ("workable", "huggingface")),
        ("https://apply.workable.com/j/81B46579FE", None),  # a job link without the account
        ("https://acme.workable.com/jobs/123", ("workable", "acme")),
        ("https://www.workable.com/pricing", None),
        ("https://myworkdayjobs.com.evil.com/x", None),
        ("https://[bad", None),
    ],
)
def test_detect_ats_m7(url, expected):
    assert detect_ats(url) == expected


@pytest.mark.parametrize(
    "ats,token,url",
    [
        ("ashby", "ramp", "https://jobs.ashbyhq.com/ramp"),
        ("workday", "nvidia.wd5/site", "https://nvidia.wd5.myworkdayjobs.com/site"),
        ("smartrecruiters", "AcmeCorp", "https://jobs.smartrecruiters.com/AcmeCorp"),
        ("workable", "huggingface", "https://apply.workable.com/huggingface"),
        ("lever", "plaid", "https://jobs.lever.co/plaid"),
    ],
)
def test_board_url_round_trips(ats, token, url):
    assert board_url(ats, token) == url
    assert detect_ats(url) == (ats, token)


def test_workday_parts():
    assert workday_parts("nvidia.wd5/nvidiaexternalcareersite") == (
        "nvidia",
        "wd5",
        "nvidiaexternalcareersite",
    )
