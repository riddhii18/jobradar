# 02 · Why this and not that

| Part | Choice | Alternatives | Answer |
|---|---|---|---|
| Backend | FastAPI | Django, Flask | Async-friendly, automatic API docs, Pydantic validation. Django's admin and ORM weren't needed; Flask needs more add-ons. |
| Task queue | Celery + Redis | RQ, Dramatiq, Procrastinate, Airflow, Prefect, cron | I needed retries, parallel workers, rate limits and schedules. Celery is the battle-tested standard. Airflow/Prefect are heavy data-pipeline tools; cron has no retries or parallelism. |
| Broker | Redis | RabbitMQ, Kafka | Light and enough at my scale. RabbitMQ and Kafka are for stronger guarantees or massive event volumes. |
| Database | PostgreSQL | MongoDB, MySQL, SQLite | The data is relational (companies → jobs → matches → ratings), and Postgres also does vector search (pgvector) and full-text search, so one database covers everything. |
| Vector search | pgvector | Pinecone, Qdrant, Chroma | Tens of thousands of vectors fit easily in Postgres. A separate vector DB is another service to run and keep in sync. I'd move to Qdrant at millions. |
| Embeddings | `bge-small` (local) | OpenAI/Gemini embedding APIs | Free, private, fast on CPU, good enough for resume–job similarity. |
| Reranker | `bge-reranker` (local) | LLM for everything, Cohere Rerank | A cross-encoder is much more accurate than embeddings alone and free locally. It cuts how many jobs reach the LLM. |
| LLM adapter | LiteLLM | Direct SDKs, LangChain | One interface to 100+ providers with fallbacks. LangChain is more abstraction than I need. |
| Local LLM runner | Ollama | vLLM, llama.cpp | Easiest way to run quantised models on a CPU-only server. vLLM targets GPUs. |
| Phase 2 agent | LangGraph | CrewAI, AutoGen | Form filling needs explicit steps, retries and a human-approval pause, which LangGraph models with interrupts. |
| Fetching | httpx + Playwright | requests, Selenium, Scrapy | Most sources are JSON APIs (httpx). I use its plain synchronous client: parallelism comes from many Celery tasks running at once, so async would add complexity for no gain. Playwright handles JS-heavy pages and is more reliable than Selenium. Scrapy targets whole-site crawling, which I don't do. |
| Phone app | React PWA | Swift, React Native, Flutter | One codebase, no Mac, no $99/year, installable on iOS with push. |
| Web server | Caddy | Nginx, Traefik | Automatic HTTPS certificates with a 3-line config. |
| Hosting | Oracle Always Free | AWS/GCP free tiers, Render, Railway | The only free tier with enough RAM (24 GB) for workers, a local LLM and Playwright, 24/7 at $0. |
| Deployment | Docker Compose | Kubernetes | One server; Kubernetes pays off only with many machines. |
| Feedback learning | Taste vectors + logistic regression | Deep learning, LLM fine-tuning | With hundreds of ratings, a simple model is explainable and won't overfit. |
