# 03 · Agents: queue vs LangGraph / CrewAI

### Q: What does "Python + queue" mean here?
Think of a restaurant kitchen. A manager writes order tickets ("check Stripe's job board", "check Netflix's job board", thousands of them) and puts them on a ticket rail (Redis). Several cooks (Celery workers) each grab the next ticket. If a dish fails because a site is down, the ticket goes back on the rail and is retried later. Celery Beat is the kitchen clock that starts the morning orders. It's plain code for scheduling, parallelism and retries, not AI.

### Q: Why didn't you build everything with LangGraph or CrewAI?
1. **Most of the work needs no reasoning.** Downloading a JSON job list or filtering "Senior" titles is deterministic. Making an LLM do it is slower, costlier and less predictable.
2. **Cost.** With CrewAI, every step becomes LLM calls. Across 10,000 job boards that's thousands of calls per run.
3. **They don't replace a queue.** Agent frameworks have no scheduler, no distributed retries and no worker pool. I'd still need Celery.
4. **Debuggability.** Deterministic code does the same thing every time; LLM agents can take surprising paths.

### Q: So where do you use an agent framework?
In the phase 2 **Apply agent**. Filling an application form needs real decisions: reading each page, mapping fields, answering questions, handling multi-step flows, and **pausing for my approval before submit**. LangGraph models that as an explicit state graph with human-in-the-loop interrupts.

### Q: One-line summary?
"I used a Celery queue for large-scale, predictable work, and LangGraph only where the AI genuinely has to make decisions, with a human approval step. Knowing when not to use an agent framework mattered as much as using one."
