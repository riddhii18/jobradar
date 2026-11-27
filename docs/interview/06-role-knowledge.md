# 06 · How the system knows about roles

### Q: Did you train a model to understand job roles?
No. The *system* learns from four sources:
1. **The LLM's existing knowledge** (in-context learning). Models already know what a Data Engineer does, or that "SDE I" ≈ "Software Engineer I". Each call gets my resume profile and the job posting.
2. **A public taxonomy: O\*NET** (US Department of Labor). A small extract ships with the app: occupations, alternate titles, related occupations and software skills. It's used for title normalisation, skill synonyms and exploration picks.
3. **Patterns in collected postings.** Which skills co-occur with which titles, and title clusters from embeddings. This stays current as the job market changes.
4. **My feedback.** Ratings, dislike reasons, Applied marks, and later interview outcomes.

### Q: Why not fine-tune an LLM?
Too little data (hundreds of ratings, not thousands of examples), it needs GPUs, and it isn't necessary. In-context reasoning plus a taxonomy plus feedback-driven ranking captures most of the value, more cheaply and explainably.

### Q: What exactly is in the O\*NET extract?
`backend/app/taxonomy/data/onet_tech.json` (~120 KB), built by `backend/scripts/build_taxonomy.py` from the O\*NET 31.0 CSV files:
- **38 tech occupations** (Software Developers, Web Developers, Data Scientists, Database Architects, Information Security Engineers, Computer Hardware Engineers…);
- **~1,800 job titles** for them (O\*NET's alternate titles plus titles workers reported), cleaned, with seniority words removed;
- **related occupations** (O\*NET's "primary" tiers, kept within the set);
- **164 software skills** from O\*NET's "Hot Technology" list, with aliases derived from the names.

The script downloads 5 CSV files politely (or reads a folder you give it) and regenerates the JSON. The app never calls O\*NET at runtime.

### Q: Is that allowed? What about ESCO?
O\*NET 31.0 is licensed **CC BY 4.0**: free to copy and adapt with credit, a link to the licence, and a note of the changes. The JSON carries all three (`source`, `license`, `changes`), and the loader docstring repeats them.

ESCO (the EU's taxonomy) can also be reused with attribution, but its download is an interactive form on the ESCO portal (no stable file URL a script can fetch), and the full CSV set is large and multilingual. O\*NET covers what the matcher needs, so ESCO is documented and left out.

### Q: How do the skill synonyms work now?
Two layers in `app/taxonomy/skills.py`:
- the **hand-made dictionary** (`k8s` = `kubernetes`, `postgres` = `postgresql`), which is the **override**;
- O\*NET's software names turned into aliases: "Amazon Web Services AWS software" → `aws` / "amazon web services"; "Structured query language SQL" → `sql`; "Oracle Java" → `java`.

`merge()` adds an O\*NET entry to the hand-made one it shares any spelling with, and drops any spelling the hand-made dictionary already uses for something else. So the hand-made dictionary always decides.

The alias rules are conservative:
- A trailing acronym counts only if it spells the words before it: "Structured query language **SQL**" yes, "Microsoft Power **BI**" no.
- A vendor-less name ("Atlassian JIRA" → `jira`) is not used when it's an everyday word: "Microsoft Excel" never becomes `excel`, because "you excel at…" is common in job posts.
- One-letter or ambiguous names (C, R, Go, Chef) are left out.

### Q: And title normalisation?
`occupation_for_title()` maps a job title to an O\*NET occupation:
1. Drop seniority and noise ("Sr.", "II", "New Grad", anything after a comma or " - "): "Sr. Backend Engineer II, Payments" → "backend engineer".
2. Look up the exact title, else the longest known multi-word title inside it.

O\*NET predates some titles (it has no "Backend Engineer" or "Product Designer"), so a short hand-made title list fills those gaps and wins over O\*NET, the same override rule as for skills.

### Q: Where does the matcher use it?
- **Skill overlap** in hybrid retrieval: resume skills are normalised with both layers, and job text is searched for every spelling.
- **Exploration picks:** after the top-ranked slots, the matcher first picks jobs whose title contains one of my related roles ("Data Engineer"), then, new with O\*NET, jobs in the **same occupation** as a related role ("ETL Developer" for "Data Warehouse Engineer": different words, same kind of job), then the next band of ranks.
- **Suggested roles:** liked AI picks are grouped by occupation instead of raw title, so "Backend Engineer II" and "Software Engineer, Payments" count together. Occupations I already target aren't suggested.

The dedupe hash still uses the plain normalised title: dedupe needs exact matches, not "same kind of job".

### Q: How are related roles suggested?
When the resume is parsed, the LLM proposes target roles and related roles, and I can edit both lists. O\*NET's related occupations are in the extract (`related_occupations()`), ready to cross-check those suggestions. Roles I keep liking through AI picks get suggested as new targets.
