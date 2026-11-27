"""LiteLLM adapter: one function, `complete_structured`, for every LLM call in the app.

What it does on each call:
1. Refuses the call if this month's logged spend has reached the budget (spend cap).
2. Tries the primary model, then the fallback model (e.g. free Gemini -> local Ollama Qwen).
3. Paces calls (LLM_MIN_INTERVAL_SECONDS apart) to stay under the free tier's rate limit.
4. Asks for JSON and validates it against a Pydantic schema; invalid output counts as a
   failure, so the next model gets a chance.
5. Logs every attempt to `llm_calls` (tokens, cost, provider, latency, error).

Cost comes from LiteLLM's price table, so on a free tier it is the list price: an upper
bound, which keeps the cap on the safe side.
"""

import json
import logging
import os
import time
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import utcnow
from app.models import LLMCall

# Use LiteLLM's bundled price table instead of downloading it at import time.
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
import litellm  # noqa: E402

log = logging.getLogger(__name__)


class LLMError(RuntimeError):
    """Every model failed (or returned output that didn't match the schema)."""


class BudgetExceeded(LLMError):
    """The monthly spend cap is reached; no LLM calls until next month."""


_last_call_at = 0.0  # time.monotonic() of this process's last LLM request


def _wait_for_rate_limit() -> None:
    """Sleep so calls from this process are at least `llm_min_interval_seconds` apart."""
    global _last_call_at
    wait = _last_call_at + get_settings().llm_min_interval_seconds - time.monotonic()
    if wait > 0:
        time.sleep(wait)
    _last_call_at = time.monotonic()


def month_start(now: datetime) -> datetime:
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def month_spend_usd(db: Session) -> float:
    since = month_start(utcnow())
    total = db.scalar(select(func.sum(LLMCall.cost_usd)).where(LLMCall.created_at >= since))
    return float(total or 0.0)


def _models() -> list[str]:
    s = get_settings()
    return [m for m in (s.llm_model, s.llm_fallback_model) if m]


def _call_kwargs(model: str) -> dict[str, Any]:
    """Provider-specific connection settings (API key, local server address)."""
    s = get_settings()
    provider = model.split("/", 1)[0]
    if provider == "gemini" and s.gemini_api_key:
        return {"api_key": s.gemini_api_key.get_secret_value()}
    if provider == "ollama":
        return {"api_base": s.ollama_api_base}
    return {}


def _cost_usd(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    try:
        prompt_cost, completion_cost = litellm.cost_per_token(
            model=model, prompt_tokens=prompt_tokens, completion_tokens=completion_tokens
        )
        return float(prompt_cost + completion_cost)
    except Exception:  # model missing from the price table (e.g. a local model)
        return 0.0


def _system_prompt[T: BaseModel](instructions: str, schema: type[T]) -> str:
    return (
        f"{instructions}\n\n"
        "Reply with one JSON object only, no prose and no code fences. "
        "It must match this JSON Schema:\n"
        f"{json.dumps(schema.model_json_schema())}"
    )


def _strip_fences(content: str) -> str:
    """Some models wrap JSON in ```json ... ``` despite being asked not to."""
    content = content.strip()
    if content.startswith("```"):
        content = content.split("\n", 1)[1] if "\n" in content else ""
        content = content.rsplit("```", 1)[0]
    return content


def complete_structured[T: BaseModel](
    db: Session,
    *,
    purpose: str,
    instructions: str,
    user_input: str,
    schema: type[T],
) -> T:
    """Ask the LLM for a JSON object matching `schema` and return it validated.

    Raises BudgetExceeded if the monthly cap is reached, LLMError if every model fails.
    """
    settings = get_settings()
    if month_spend_usd(db) >= settings.llm_monthly_budget_usd:
        raise BudgetExceeded(
            f"monthly LLM budget of ${settings.llm_monthly_budget_usd:.2f} reached"
        )

    messages = [
        {"role": "system", "content": _system_prompt(instructions, schema)},
        {"role": "user", "content": user_input},
    ]
    errors: list[str] = []
    for model in _models():
        started = time.perf_counter()
        call = LLMCall(purpose=purpose, model=model, provider=model.split("/", 1)[0])
        local = model.startswith("ollama/")
        if not local:  # local models have no rate limit
            _wait_for_rate_limit()
        try:
            response = litellm.completion(
                model=model,
                messages=messages,
                response_format={"type": "json_object"},
                temperature=0,
                timeout=settings.ollama_timeout_seconds if local else settings.llm_timeout_seconds,
                **_call_kwargs(model),
            )
            usage = getattr(response, "usage", None)
            call.prompt_tokens = getattr(usage, "prompt_tokens", 0) or 0
            call.completion_tokens = getattr(usage, "completion_tokens", 0) or 0
            call.cost_usd = _cost_usd(model, call.prompt_tokens, call.completion_tokens)
            content = response.choices[0].message.content or ""
            result = schema.model_validate_json(_strip_fences(content))
            call.success = True
            return result
        except ValidationError as exc:  # not JSON, or JSON of the wrong shape
            call.success = False
            call.error = f"invalid output: {exc}"[:2000]
        except Exception as exc:  # provider error, rate limit, timeout, server down...
            call.success = False
            call.error = f"{type(exc).__name__}: {exc}"[:2000]
        finally:
            call.latency_ms = int((time.perf_counter() - started) * 1000)
            db.add(call)
            db.commit()
        log.warning("LLM %s failed for %s: %s", model, purpose, call.error)
        errors.append(f"{model}: {call.error}")
    raise LLMError("all models failed: " + " | ".join(errors))
