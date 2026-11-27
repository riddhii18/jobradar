from datetime import timedelta

import pytest
from pydantic import BaseModel

from app.db import SessionLocal, utcnow
from app.llm import BudgetExceeded, LLMError, complete_structured, month_spend_usd
from app.llm.adapter import month_start
from app.models import LLMCall


class Answer(BaseModel):
    score: int
    reason: str


def ask(db):
    return complete_structured(
        db, purpose="test", instructions="Rate it.", user_input="a job", schema=Answer
    )


def test_returns_validated_output_and_logs_the_call(fake_llm):
    fake_llm.reply_json({"score": 80, "reason": "good fit"})
    with SessionLocal() as db:
        result = ask(db)
        assert result == Answer(score=80, reason="good fit")
        call = db.query(LLMCall).one()
    assert fake_llm.calls == ["gemini/gemini-3.1-flash-lite"]
    assert call.success and call.provider == "gemini" and call.purpose == "test"
    assert (call.prompt_tokens, call.completion_tokens) == (1000, 500)
    assert call.cost_usd > 0  # priced from LiteLLM's table


def test_code_fenced_json_is_accepted(fake_llm):
    fake_llm.replies.append('```json\n{"score": 1, "reason": "x"}\n```')
    with SessionLocal() as db:
        assert ask(db).score == 1


def test_invalid_output_falls_back_to_next_model(fake_llm):
    fake_llm.reply_json({"score": "very high"})  # wrong shape
    fake_llm.reply_json({"score": 60, "reason": "ok"})
    with SessionLocal() as db:
        assert ask(db).score == 60
        calls = db.query(LLMCall).order_by(LLMCall.id).all()
    assert fake_llm.calls == ["gemini/gemini-3.1-flash-lite", "ollama/qwen2.5:3b"]
    assert [c.success for c in calls] == [False, True]
    assert "invalid output" in calls[0].error
    assert calls[1].cost_usd == 0  # local model is free


def test_provider_error_falls_back_and_all_failing_raises(fake_llm):
    fake_llm.replies += [RuntimeError("rate limited"), RuntimeError("ollama down")]
    with SessionLocal() as db, pytest.raises(LLMError, match="rate limited"):
        ask(db)
    with SessionLocal() as db:
        assert db.query(LLMCall).filter(LLMCall.success.is_(False)).count() == 2


def test_spend_cap_blocks_calls(fake_llm):
    with SessionLocal() as db:
        db.add(LLMCall(purpose="old", model="m", provider="p", cost_usd=1.0, success=True))
        db.commit()
        with pytest.raises(BudgetExceeded):
            ask(db)
    assert fake_llm.calls == []  # never reached the provider


def test_spend_from_last_month_does_not_count():
    last_month = month_start(utcnow()) - timedelta(days=1)
    with SessionLocal() as db:
        db.add(
            LLMCall(
                purpose="old",
                model="m",
                provider="p",
                cost_usd=5.0,
                success=True,
                created_at=last_month,
            )
        )
        db.add(LLMCall(purpose="new", model="m", provider="p", cost_usd=0.25, success=True))
        db.commit()
        assert month_spend_usd(db) == pytest.approx(0.25)


def test_calls_are_paced_for_the_free_tier(fake_llm, monkeypatch):
    from app.llm import adapter

    clock = [100.0]
    sleeps: list[float] = []
    monkeypatch.setattr(adapter.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(adapter.time, "sleep", lambda s: sleeps.append(s))
    monkeypatch.setattr(adapter, "_last_call_at", 0.0)
    monkeypatch.setenv("LLM_MIN_INTERVAL_SECONDS", "4")
    adapter.get_settings.cache_clear()
    try:
        with SessionLocal() as db:
            fake_llm.reply_json({"score": 1, "reason": "a"})
            ask(db)  # first call: no wait
            clock[0] += 1.5
            fake_llm.reply_json({"score": 2, "reason": "b"})
            ask(db)  # 1.5 s later: waits the remaining 2.5 s
    finally:
        adapter.get_settings.cache_clear()
    assert sleeps == [pytest.approx(2.5)]
