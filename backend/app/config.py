"""App settings, read from environment variables (and `.env` in local dev)."""

from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://jobradar:jobradar@localhost:5432/jobradar"
    redis_url: str = "redis://localhost:6379/0"

    # Login sessions
    session_days: int = 30
    cookie_secure: bool = True  # set False only for local http:// development
    # False = laptop mode: no login screen; everything belongs to one local user. Only safe
    # when the app listens on 127.0.0.1 (BIND_ADDRESS); app/local_guard.py adds the
    # browser-side protections that replace the login.
    login_required: bool = True
    # Host names the app answers to when login is off (blocks DNS-rebinding attacks).
    local_hosts: str = "localhost,127.0.0.1,[::1]"
    # Login rate limit: this many failed logins from one IP address within the window
    # blocks that address until the oldest failure falls out of the window.
    login_max_failures: int = 5
    login_window_seconds: int = 15 * 60

    # Swagger UI at /docs (and /openapi.json). Off in production: no need to publish a map
    # of the API. The dev compose file turns it on.
    enable_api_docs: bool = False

    # Celery: run tasks inline instead of via Redis (used by tests)
    celery_always_eager: bool = False

    # LLM (all calls go through app/llm). Models use LiteLLM names: "<provider>/<model>".
    llm_model: str = "gemini/gemini-3.1-flash-lite"
    llm_fallback_model: str | None = "ollama/qwen2.5:3b"  # empty = no fallback
    llm_monthly_budget_usd: float = 5.0  # LLM calls are refused once this month's spend hits it
    llm_timeout_seconds: float = 60.0
    # A local model on 4 ARM cores answers a judge prompt in tens of seconds, not seconds.
    ollama_timeout_seconds: float = 180.0
    # Wait at least this long between LLM calls in one worker process. 4 s = 15 requests a
    # minute, the free Gemini tier's limit; a burst of 50 judge calls would get 429 errors.
    llm_min_interval_seconds: float = 4.0
    gemini_api_key: SecretStr | None = None
    ollama_api_base: str = "http://localhost:11434"

    # Learned weights (M9): train once this many ratings exist; nightly retrain after this
    # many new ones.
    learn_min_ratings: int = 50
    learn_retrain_new_ratings: int = 10

    # Resume uploads
    upload_dir: str = "uploads"
    max_upload_mb: int = 5

    # Collectors: put a URL or email in the User-Agent so site owners can reach you.
    crawler_contact: str = ""

    # Discovery (M7): pending job boards checked per batch (hourly), one API call each.
    discovery_verify_batch: int = 100
    # Common Crawl seed agent (monthly): at most this many new boards queued per ATS per run.
    commoncrawl_max_new: int = 500
    # CDX result pages read per URL pattern per run, and seconds between index requests.
    commoncrawl_max_pages: int = 30
    commoncrawl_min_interval_seconds: float = 5.0

    # Job API feeds (M7, free tiers). Each feed is skipped while its key is empty.
    adzuna_app_id: str = ""
    adzuna_app_key: SecretStr | None = None
    adzuna_country: str = "us"
    jooble_api_key: SecretStr | None = None
    usajobs_api_key: SecretStr | None = None
    usajobs_email: str = ""  # USAJobs requires your email as the User-Agent
    # Community new-grad lists on GitHub (no key). Tests turn this off.
    github_newgrad_enabled: bool = True
    # Search queries per feed per day (from the resume's search_queries).
    feed_max_queries: int = 3

    # LinkedIn Alert Reader (M8): a SECOND Gmail inbox that only receives forwarded LinkedIn
    # job-alert emails, read over IMAP with a Gmail app password (docs/linkedin-alerts.md).
    # Skipped while IMAP_HOST / IMAP_USER / IMAP_APP_PASSWORD are empty.
    imap_host: str = ""
    imap_port: int = 993
    imap_user: str = ""
    imap_app_password: SecretStr | None = None
    imap_folder: str = "INBOX"
    # Comma-separated sender addresses whose emails are job alerts.
    linkedin_alert_senders: str = "jobalerts-noreply@linkedin.com,jobs-noreply@linkedin.com"
    imap_max_messages: int = 50  # unseen alert emails read per run

    # Web push (M8). Generate the keys once: python -m app.cli generate-vapid
    # Skipped while the keys are empty. VAPID_SUBJECT is a mailto: or https: contact.
    vapid_public_key: str = ""
    vapid_private_key: SecretStr | None = None
    vapid_subject: str = ""

    # Career-Page Reader (M8): companies with ats="custom" that I watch, rendered with a
    # headless browser. Caps per company per run, and seconds between pages on one host.
    career_page_max_pages: int = 3
    career_page_max_chars: int = 24_000  # cleaned text sent to the LLM (~6k tokens)
    career_page_min_interval_seconds: float = 10.0
    career_page_timeout_seconds: float = 30.0

    # Embeddings (local CPU model, downloaded on first use)
    embedding_model: str = "BAAI/bge-small-en-v1.5"

    def alert_senders(self) -> set[str]:
        return {s.strip().lower() for s in self.linkedin_alert_senders.split(",") if s.strip()}

    def imap_configured(self) -> bool:
        return bool(self.imap_host and self.imap_user and self.imap_app_password)

    def push_configured(self) -> bool:
        return bool(self.vapid_public_key and self.vapid_private_key and self.vapid_subject)


@lru_cache
def get_settings() -> Settings:
    return Settings()
