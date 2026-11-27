# 04 · Matching pipeline

### Q: How do you decide which jobs are relevant?
A multi-stage ranking funnel. Each stage is more accurate and more expensive than the one before:

1. **Deal-breakers (rules, free).** Level, job type, location/remote, visa, excluded companies/keywords. Each rule can be *hard* (hide) or *soft* (lower the score). Level comes from my real experience in the resume. Jobs asking up to N more years are kept and labelled **Stretch** (N = 0 in Focused mode, 2 in Balanced, 3 in Explore); clearly senior titles (Staff, Principal, Director, VP, Head of) and postings asking ≥ my years + N + 1 are hidden. The years come from a regex over the description ("3-5 years of experience" → 3; lines marked "preferred" are skipped) and from the title ("II" ≈ 2 years, "III" ≈ 4, "Senior" ≈ 5). Hidden jobs keep their reason, so I can audit the rules.
2. **Hybrid retrieval (free, local) → top ~200.** Postgres full-text search catches exact terms like "Kubernetes" or "C++". pgvector embeddings catch meaning ("built REST APIs in FastAPI" ≈ "backend Python web frameworks"). Skill overlap uses a synonym dictionary ("k8s" = Kubernetes). The blend is 0.35 keyword + 0.45 meaning + 0.20 skills, each on a 0–1 scale.
3. **Cross-encoder reranker (free, local) → top ~50.** `bge-reranker` reads resume and job together, which is more accurate than comparing fingerprints separately.
4. **LLM judge (top ~50 only).** Returns structured JSON: score 0–100, level fit, matched/missing skills and 2–4 reasons. Validated with Pydantic and cached per (resume version, job dedupe hash), so a job is paid for once per resume version and duplicate copies share the answer. The system prompt (instructions + my profile) is identical for every job, so providers with prompt caching reuse it.
5. **Final score** = 50% LLM + 30% retrieval/rerank + 10% freshness + 10% personal taste. Labels: Strong (75+), Possible (55–74), Stretch, AI pick, Hidden. If a part is missing (e.g. the LLM didn't judge the job), the other weights are renormalised to add up to 1.

### Q: What happens when the LLM budget runs out?
The adapter refuses calls once this month's logged spend reaches the cap. The judge stops for that run, and jobs are ranked on retrieval/rerank, freshness and taste alone. Nothing fails; the feed just has fewer AI reasons until next month.

### Q: What happens when I change a setting?
Only the cheap part re-runs: the deal-breakers over every job and the final scores of the ranked jobs. No embeddings, reranker or LLM calls.

### Q: Why not just send every job to the LLM?
Cost, latency and rate limits. Thousands of jobs go through free stages, and only ~50 per run reach the LLM. It's the same retrieve → rerank → judge pattern real search and recommendation systems use.

### Q: Won't the funnel miss jobs that are relevant but worded differently?
That's why I reserve about 10 of the ~50 LLM slots for **exploration picks**: first jobs whose titles match the related roles from my resume profile, then the next band of ranks (Focused 5 slots, Balanced 10, Explore 20). If the LLM sees transferable skills, the job is shown as an **AI pick** with reasons. It's the exploration vs exploitation trade-off from recommender systems.

### Q: How do you know the matching is any good?
A labelled eval set of ~60 (resume, job) pairs. `backend/scripts/eval_matching.py` reports precision@10 after each stage (retrieval only, + reranker, + LLM), so every prompt or weight change is measured, not guessed. The Runs page also shows the funnel counts per run.

### Q: Why is it explainable?
Every job shows *why*: matched skills, missing skills, the LLM's reasons, or the deal-breaker that hid it. All weights and thresholds are settings, not hard-coded.
