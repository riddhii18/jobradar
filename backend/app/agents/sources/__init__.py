"""Job-board collectors, one module per ATS. Each module has:

collect(client, token, company_name, known) -> list[RawPosting]
    Poll one board. `known` = external ids already stored for it, so collectors that
    need one extra call per posting (Workday, SmartRecruiters) only make it for new ones.
verify(client, token) -> str | None
    One cheap call used by Discovery: the company name ("" if the API has none) when the
    board exists, None when it doesn't. HTTP errors (404...) are raised.
"""

from collections.abc import Callable

from app.agents.sources import ashby, greenhouse, lever, smartrecruiters, workable, workday
from app.agents.sources.base import RawPosting
from app.http.polite_fetch import PoliteClient

Collector = Callable[..., list[RawPosting]]
Verifier = Callable[[PoliteClient, str], str | None]

MODULES = {
    "greenhouse": greenhouse,
    "lever": lever,
    "ashby": ashby,
    "workday": workday,
    "smartrecruiters": smartrecruiters,
    "workable": workable,
}
COLLECTORS: dict[str, Collector] = {ats: m.collect for ats, m in MODULES.items()}
VERIFIERS: dict[str, Verifier] = {ats: m.verify for ats, m in MODULES.items()}
