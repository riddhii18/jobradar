"""Build app/taxonomy/data/onet_tech.json: a small O*NET extract for tech roles.

    python -m scripts.build_taxonomy                 # downloads 4 CSV files (~10 MB) politely
    python -m scripts.build_taxonomy --src DIR       # or use CSVs you already downloaded

Source: the O*NET 31.0 Database (https://www.onetcenter.org/database.html) by the U.S.
Department of Labor, Employment and Training Administration (USDOL/ETA), used under the
CC BY 4.0 licence (https://creativecommons.org/licenses/by/4.0/). Changes: we keep ~40
technology occupations, their job titles, related occupations (primary tiers only) and the
software they list as "Hot Technology", and we derive skill aliases from those names.

Files used (db_31_0_csv): occupation_data.csv, job_titles.csv (alternate titles),
sample_of_reported_titles.csv, related_occupations.csv, software_skills.csv.

ESCO (the EU's taxonomy) was considered too: its licence allows reuse with attribution,
but its download is an interactive form on the ESCO portal (no stable file URL), and the
full CSV set is large and multilingual. O*NET covers what the matcher needs, so ESCO is
left out for now.
"""

import argparse
import csv
import json
import re
import tempfile
from collections import defaultdict
from pathlib import Path

ONET_VERSION = "31.0"
BASE = "https://www.onetcenter.org/dl_files/database/db_31_0_csv/"
FILES = (
    "occupation_data.csv",
    "job_titles.csv",
    "sample_of_reported_titles.csv",
    "related_occupations.csv",
    "software_skills.csv",
)
OUT = Path(__file__).resolve().parents[1] / "app" / "taxonomy" / "data" / "onet_tech.json"

# The tech occupations we keep. Order matters: when two occupations list the same title,
# the earlier one wins (e.g. "Software Engineer" belongs to Software Developers).
OCCUPATIONS = [
    "15-1252.00",  # Software Developers
    "15-1254.00",  # Web Developers
    "15-1253.00",  # Software QA Analysts and Testers
    "15-1251.00",  # Computer Programmers
    "15-2051.00",  # Data Scientists
    "15-2051.01",  # Business Intelligence Analysts
    "15-1243.00",  # Database Architects
    "15-1243.01",  # Data Warehousing Specialists
    "15-1242.00",  # Database Administrators
    "15-1299.08",  # Computer Systems Engineers/Architects
    "15-1241.00",  # Computer Network Architects
    "15-1244.00",  # Network and Computer Systems Administrators
    "15-1212.00",  # Information Security Analysts
    "15-1299.05",  # Information Security Engineers
    "15-1299.04",  # Penetration Testers
    "15-1299.06",  # Digital Forensics Analysts
    "15-1221.00",  # Computer and Information Research Scientists
    "15-1211.00",  # Computer Systems Analysts
    "15-1211.01",  # Health Informatics Specialists
    "15-1255.00",  # Web and Digital Interface Designers
    "15-1255.01",  # Video Game Designers
    "15-1299.07",  # Blockchain Engineers
    "15-1299.09",  # IT Project Managers
    "15-1299.01",  # Web Administrators
    "15-1299.02",  # GIS Technologists
    "15-1231.00",  # Computer Network Support Specialists
    "15-1232.00",  # Computer User Support Specialists
    "15-1241.01",  # Telecommunications Engineering Specialists
    "15-2041.00",  # Statisticians
    "15-2031.00",  # Operations Research Analysts
    "15-2099.01",  # Bioinformatics Technicians
    "17-2061.00",  # Computer Hardware Engineers
    "17-2071.00",  # Electrical Engineers
    "17-2072.00",  # Electronics Engineers
    "17-2199.08",  # Robotics Engineers
    "17-2199.05",  # Mechatronics Engineers
    "11-3021.00",  # Computer and Information Systems Managers
    "13-1082.00",  # Project Management Specialists
]

# Longest first: "amazon web services aws cloudformation" -> "cloudformation".
VENDORS = (
    "amazon web services aws", "amazon web services", "the mathworks", "dassault systemes",
    "microsoft", "oracle", "apache", "amazon", "google", "atlassian", "adobe", "ibm",
    "red hat", "sap", "salesforce", "esri", "apple", "facebook", "meta", "hashicorp",
    "jetbrains", "github", "elastic", "mongodb", "nvidia", "autodesk", "bentley", "cisco",
)  # fmt: skip
# Words that are skills only with their vendor in front ("excel at", "word of mouth").
NOT_ALONE = {
    "word", "access", "project", "office", "outlook", "teams", "excel", "windows", "publisher",
    "power", "edge", "forms", "dynamics", "search", "cloud", "database", "server", "lens",
    "analytics", "visual basic", "notebook", "glue", "lambda", "batch", "functions", "pages",
    "numbers", "keynote", "keys", "mail", "docs", "sheets", "drive", "slides", "workspace",
    "classroom", "meet", "chat", "sites", "photos", "maps", "store",
}  # fmt: skip
# Too ambiguous to look for in job text at all (one letter, or an everyday word).
SKIP_SKILLS = {"c", "r", "go", "d", "s", "ada", "chef", "puppet", "salt"}
SENIORITY = re.compile(r"\b(senior|sr|junior|jr|lead|staff|principal|intern|entry level)\b")


def download(dest: Path) -> None:
    from app.http.polite_fetch import PoliteClient

    client = PoliteClient(min_interval=2.0, timeout=120.0)
    for name in FILES:
        (dest / name).write_bytes(client.get(BASE + name).content)
        print("downloaded", name)


def rows(src: Path, name: str) -> list[dict[str, str]]:
    with (src / name).open(encoding="utf-8") as f:
        return list(csv.DictReader(f))


def clean_title(title: str) -> str:
    """'DevOps Engineer (Development Operations Engineer)' -> 'devops engineer'."""
    title = re.sub(r"\(.*?\)", " ", title)
    return " ".join(re.sub(r"[^a-z0-9+#./ ]+", " ", title.lower()).split())


def skill_entry(name: str) -> tuple[str, list[str]] | None:
    """O*NET software name -> (canonical, aliases).

    'Amazon Web Services AWS software' -> ('aws', ['amazon web services aws',
                                                   'amazon web services'])
    'Oracle Java' -> ('java', ['oracle java'])      'Microsoft Excel' -> ('microsoft excel', [])
    """
    base = re.sub(r"\s+software$", "", name.strip())
    lowered = base.lower()
    spellings = [lowered]
    words = base.split()
    acronym = None
    # A trailing acronym that spells the words before it: "Structured query language SQL".
    if len(words) > 2 and re.fullmatch(r"[A-Z]{2,6}", words[-1]):
        n = len(words[-1])
        initials = "".join(w[0] for w in words[-1 - n : -1]).upper()
        if initials == words[-1]:
            acronym = words[-1].lower()
            spellings.append(" ".join(words[:-1]).lower())
    stripped = lowered
    for vendor in VENDORS:
        if lowered.startswith(vendor + " "):
            stripped = lowered[len(vendor) + 1 :]
            break
    if not acronym and stripped != lowered and stripped not in NOT_ALONE and len(stripped) > 2:
        spellings.append(stripped)
    if acronym:
        spellings.append(acronym)
    spellings = [s for s in dict.fromkeys(spellings) if s and s not in SKIP_SKILLS]
    if not spellings:
        return None
    # Canonical: the acronym, else the vendor-less name, else the full name.
    if acronym and acronym in spellings:
        canonical = acronym
    elif stripped in spellings:
        canonical = stripped
    else:
        canonical = spellings[0]
    return canonical, [s for s in spellings if s != canonical]


def build(src: Path) -> dict:
    keep = set(OCCUPATIONS)
    occ = {
        r["O*NET-SOC Code"]: r
        for r in rows(src, "occupation_data.csv")
        if r["O*NET-SOC Code"] in keep
    }
    titles: dict[str, list[str]] = defaultdict(list)
    for r in rows(src, "job_titles.csv"):
        if r["O*NET-SOC Code"] in keep:
            titles[r["O*NET-SOC Code"]] += [r["Job Title"], r.get("Short Title") or ""]
    for r in rows(src, "sample_of_reported_titles.csv"):
        if r["O*NET-SOC Code"] in keep:
            titles[r["O*NET-SOC Code"]].append(r["Reported Job Title"])
    related: dict[str, list[str]] = defaultdict(list)
    for r in rows(src, "related_occupations.csv"):
        code, other = r["O*NET-SOC Code"], r["Related O*NET-SOC Code"]
        if code in keep and other in keep and r["Relatedness Tier"].startswith("Primary"):
            related[code].append(other)
    tech: dict[str, list[str]] = defaultdict(list)
    for r in rows(src, "software_skills.csv"):
        if r["O*NET-SOC Code"] in keep and r["Hot Technology"] == "Y":
            tech[r["O*NET-SOC Code"]].append(r["Workplace Example"])

    skills: dict[str, list[str]] = {}
    occupations = []
    for code in OCCUPATIONS:
        if code not in occ:
            continue
        canon_skills = []
        for name in dict.fromkeys(tech[code]):
            entry = skill_entry(name)
            if entry is None:
                continue
            canonical, aliases = entry
            skills.setdefault(canonical, [])
            skills[canonical] = list(dict.fromkeys(skills[canonical] + aliases))
            canon_skills.append(canonical)
        names = [clean_title(t) for t in [occ[code]["Title"], *titles[code]] if t]
        names = [n for n in dict.fromkeys(names) if n and not SENIORITY.search(n)]
        occupations.append(
            {
                "code": code,
                "title": occ[code]["Title"],
                "titles": names,
                "related": list(dict.fromkeys(related[code]))[:6],
                "skills": list(dict.fromkeys(canon_skills)),
            }
        )
    return {
        "source": f"O*NET {ONET_VERSION} Database, U.S. Department of Labor, Employment and "
        "Training Administration (USDOL/ETA). https://www.onetcenter.org/database.html",
        "license": "CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/). O*NET is a "
        "trademark of USDOL/ETA.",
        "changes": "Kept ~40 technology occupations: cleaned job titles, primary related "
        "occupations within the set, and 'Hot Technology' software with derived aliases. "
        "Built by backend/scripts/build_taxonomy.py.",
        "occupations": occupations,
        "skills": dict(sorted(skills.items())),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--src", type=Path, help="folder with the O*NET CSV files")
    args = parser.parse_args()
    if args.src:
        data = build(args.src)
    else:
        with tempfile.TemporaryDirectory() as tmp:
            download(Path(tmp))
            data = build(Path(tmp))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    n_titles = sum(len(o["titles"]) for o in data["occupations"])
    print(f"wrote {OUT}: {len(data['occupations'])} occupations, {n_titles} titles, "
          f"{len(data['skills'])} skills")  # fmt: skip


if __name__ == "__main__":
    main()
