# 09 · LLM choice and cost

### Q: Which LLM do you use and why?
A free API tier (Gemini or Groq; now `gemini-3.1-flash-lite`, fast and cheap with generous free limits) as the main model, with **Qwen running locally on my VM through Ollama** as an automatic fallback when rate limits are hit. Paid Qwen through OpenRouter is a one-line config switch if I need more reliability.

### Q: Isn't a free or small model too weak?
The LLM is a *second opinion* on the top ~50 jobs, not the whole system. Rules, hybrid retrieval, a cross-encoder reranker and my feedback do most of the work, so a mid-size model is enough. Every output is schema-validated, and an eval set measures quality.

### Q: How do you switch providers?
All calls go through **LiteLLM**, one interface for 100+ providers. The model name is a setting. Fallback order: primary API → local Qwen.

### Q: Where is the LLM used?
Only in four places: parsing the resume, reading pasted LinkedIn job text, reading custom career pages (only when the page changed), and judging the top matches. Everything else is deterministic.

### Q: How do you control cost?
- The funnel, so only ~50 jobs per run reach the LLM
- Caching per (resume version, job), so nothing is judged twice
- Hash-based change detection on career pages
- Every call logged with tokens and cost in `llm_calls`
- A monthly spend cap that stops LLM calls when reached

### Q: How do you make LLM output reliable enough to store?
Every call goes through one function, `complete_structured`, that takes a Pydantic schema. The schema's JSON Schema goes into the system prompt, the model is asked for JSON mode at temperature 0, and the reply is validated with Pydantic. Output that doesn't validate counts as a failure, exactly like a timeout, so the next model in the fallback order gets a try. If every model fails, the task fails with a clear error and can be retried; nothing half-parsed is saved.

### Q: How do you stay under the free tier's rate limit?
The first real run sent 50 judge calls in a burst and 30 came back as HTTP 429. Now the adapter paces itself: each worker process waits until `LLM_MIN_INTERVAL_SECONDS` (default 4 s, i.e. 15 requests a minute) have passed since its last call. It's one timestamp and a `sleep`, easy to reason about, and a judged run of 50 jobs takes about 3–4 minutes, which is fine for a scheduled job. Local Ollama calls aren't paced. If a call still fails, the job simply keeps its retrieval/rerank score.

### Q: How does the spend cap actually work?
Each attempt, successful or not, is a row in `llm_calls` with tokens, cost, provider and latency. Before a call, the adapter sums this month's `cost_usd`; if it has reached `LLM_MONTHLY_BUDGET_USD`, it raises `BudgetExceeded` without contacting any provider. Cost comes from LiteLLM's price table, so on a free tier it records the list price. That over-counts on purpose: the cap errs on the safe side, and the log shows what the same usage would cost on a paid plan.

### Q: How is the resume turned into something the matcher can use?
The upload API only checks the file (PDF or DOCX by extension *and* first bytes, 5 MB max), stores it under a random name and queues the Resume Reader agent. The agent extracts text (pypdf / mammoth), asks the LLM for a `CandidateProfile` (contact, education with graduation date, experiences, projects, skills by category, years of experience, inferred level, target and related roles, search queries), then embeds a compact text version of the profile with `bge-small` into a pgvector column. Each upload is a new version; a database partial unique index guarantees only one is active. The user can correct any field with overrides, which are stored separately so the AI's original answer is kept.
