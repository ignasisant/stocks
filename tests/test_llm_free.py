"""Free-chain fallback semantics (llm/__init__.py) — pure, no network, no secrets."""

import json
import time
from pathlib import Path

import pytest

import stocks.llm as llm
from stocks import storage
from stocks.chat import engine
from stocks.llm import FreeTierExhausted, _FreeBackend
from tests.patching import patch_engine


def _ok(bid, chunks):
    def stream(api_key, model, system, messages):
        yield from chunks

    return _FreeBackend(bid, f"key-{bid}", f"model-{bid}", stream)


def _dead(bid, exc=None):
    exc = exc or RuntimeError("429 rate limited")

    def stream(api_key, model, system, messages):
        raise exc
        yield  # unreachable; makes this a generator like the real backends

    return _FreeBackend(bid, f"key-{bid}", f"model-{bid}", stream)


def _dies_midway(bid, exc):
    def stream(api_key, model, system, messages):
        yield "partial "
        raise exc

    return _FreeBackend(bid, f"key-{bid}", f"model-{bid}", stream)


def test_first_healthy_backend_wins(monkeypatch):
    monkeypatch.setattr(
        llm, "_free_backends",
        lambda: [_ok("groq", ["g1", "g2"]), _ok("openrouter", ["c"])],
    )
    assert list(llm._free_stream("", "auto", "sys", [])) == ["g1", "g2"]


def test_falls_back_when_first_backend_fails(monkeypatch):
    monkeypatch.setattr(
        llm, "_free_backends", lambda: [_dead("groq"), _ok("openrouter", ["a", "b"])]
    )
    assert list(llm._free_stream("", "auto", "sys", [])) == ["a", "b"]


def test_exhausted_when_all_backends_fail(monkeypatch):
    monkeypatch.setattr(llm, "_free_backends", lambda: [_dead("a"), _dead("b")])
    with pytest.raises(FreeTierExhausted):
        list(llm._free_stream("", "auto", "sys", []))


def test_exhausted_when_unconfigured(monkeypatch):
    monkeypatch.setattr(llm, "_free_backends", lambda: [])
    with pytest.raises(FreeTierExhausted):
        list(llm._free_stream("", "auto", "sys", []))


def test_mid_answer_failure_reraises_instead_of_switching(monkeypatch):
    # Once text has streamed to the screen, hopping to another backend would
    # splice two half-answers from different models — re-raise instead.
    boom = RuntimeError("connection reset")
    monkeypatch.setattr(
        llm, "_free_backends", lambda: [_dies_midway("a", boom), _ok("b", ["never"])]
    )
    out = []
    with pytest.raises(RuntimeError, match="connection reset"):
        for chunk in llm._free_stream("", "auto", "sys", []):
            out.append(chunk)
    assert out == ["partial "]


class _FakeModels:
    def __init__(self, ids):
        self._ids = ids

    def list(self):
        return [type("M", (), {"id": i})() for i in self._ids]


def _fake_openai(ids):
    """Stands in for openai.OpenAI so _live_model can read a /models list."""

    class _Client:
        def __init__(self, **kw):
            self.models = _FakeModels(ids)

    return _Client


def _retired(bid, live_model=None):
    """A backend whose configured slug is gone; `live_model` answers instead."""
    gone = RuntimeError(f"Error code: 404 - model_not_found: The model "
                        f"`model-{bid}` does not exist")

    def stream(api_key, model, system, messages):
        if model != live_model:
            raise gone
        yield f"{model}-said-hi"

    return _FreeBackend(bid, f"key-{bid}", f"model-{bid}", stream,
                        f"https://{bid}.example/v1")


@pytest.fixture(autouse=True)
def _clear_live_model_cache():
    for memo in (llm._free_live_model, llm._free_gone, llm._tpm_skew,
                 llm._tpm_limit):
        memo.clear()
    yield
    for memo in (llm._free_live_model, llm._free_gone, llm._tpm_skew,
                 llm._tpm_limit):
        memo.clear()


def test_retired_slug_is_replaced_from_the_backends_model_list(monkeypatch):
    b = _retired("groq", live_model="llama-9-instant")
    monkeypatch.setattr(llm, "_free_backends", lambda: [b])
    monkeypatch.setattr("openai.OpenAI",
                        _fake_openai(["whisper-large-v3", "llama-9-instant"]))
    assert list(llm._free_stream("", "auto", "sys", [])) == ["llama-9-instant-said-hi"]


def test_a_proven_replacement_is_reused_for_the_next_call(monkeypatch):
    monkeypatch.setattr(llm, "_free_secrets",
                        lambda: {"groq": "gsk-x", "groq_model": "retired-slug"})
    llm._free_live_model["groq"] = "llama-9-instant"
    assert llm._free_backends()[0].model == "llama-9-instant"


def test_only_a_retired_model_triggers_the_model_list(monkeypatch):
    # A rate limit must fall straight through to the next backend: asking for
    # /models would spend a request on a tier that is already over its cap.
    calls = []
    monkeypatch.setattr(llm, "_live_model", lambda b: calls.append(b.id))
    monkeypatch.setattr(
        llm, "_free_backends", lambda: [_dead("groq"), _ok("openrouter", ["c"])]
    )
    assert list(llm._free_stream("", "auto", "sys", [])) == ["c"]
    assert calls == []


def test_backend_that_hides_its_model_list_falls_through(monkeypatch):
    monkeypatch.setattr(
        llm, "_free_backends",
        lambda: [_retired("groq", live_model="never"), _ok("openrouter", ["c"])],
    )

    def _boom(**kw):
        raise RuntimeError("403 Forbidden")

    monkeypatch.setattr("openai.OpenAI", _boom)
    assert list(llm._free_stream("", "auto", "sys", [])) == ["c"]


def test_cerebras_left_the_chain(monkeypatch):
    # Every model has answered 402 since 2026-08-31: a key in the secrets must
    # not put the dead hop back.
    monkeypatch.setattr(llm, "_free_secrets", lambda: {"cerebras": "csk-x"})
    assert llm._free_backends() == []


def _capped(bid, chunks, tpm, seen):
    def stream(api_key, model, system, messages):
        seen.append((bid, messages))
        yield from chunks

    return _FreeBackend(bid, f"key-{bid}", f"model-{bid}", stream, tpm=tpm)


def _thread(turns, words=400):
    return [{"role": "user" if i % 2 == 0 else "assistant",
             "content": f"turn {i} " + "word " * words} for i in range(turns)]


def test_groq_carries_its_free_tier_cap(monkeypatch):
    monkeypatch.setattr(llm, "_free_secrets",
                        lambda: {"groq": "gsk-x", "openrouter": "sk-or-x"})
    groq, openrouter, *_ = llm._free_backends()
    assert (groq.tpm, openrouter.tpm) == (8000, 0)
    monkeypatch.setattr(llm, "_free_secrets",
                        lambda: {"groq": "gsk-x", "groq_tpm": "30000"})
    assert llm._free_backends()[0].tpm == 30000


def test_a_turn_that_fits_the_cap_goes_to_groq_untouched(monkeypatch):
    seen = []
    thread = _thread(2, words=50)
    monkeypatch.setattr(llm, "_free_backends", lambda: [
        _capped("groq", ["g"], 8000, seen), _capped("openrouter", ["o"], 0, seen)])
    assert list(llm._free_stream("", "auto", "sys", thread)) == ["g"]
    assert seen == [("groq", thread)]


def test_a_turn_over_the_cap_tries_the_uncapped_backend_first(monkeypatch):
    # Groq refuses a request over its per-minute cap outright (413), so the
    # whole thread goes to a backend that can take it before Groq is asked.
    seen = []
    thread = _thread(40)
    monkeypatch.setattr(llm, "_free_backends", lambda: [
        _capped("groq", ["g"], 8000, seen), _capped("openrouter", ["o"], 0, seen)])
    assert list(llm._free_stream("", "auto", "sys", thread)) == ["o"]
    assert seen == [("openrouter", thread)]


def test_groq_is_the_last_resort_with_the_thread_cut_to_its_cap(monkeypatch):
    from stocks.llm import tokens

    seen = []
    thread = _thread(40)
    monkeypatch.setattr(llm, "_free_backends", lambda: [
        _capped("groq", ["g"], 8000, seen), _dead("openrouter")])
    assert list(llm._free_stream("", "auto", "sys", thread)) == ["g"]
    (bid, sent), = seen
    assert bid == "groq"
    assert sent[-1] == thread[-1]  # the question survives; old turns went
    assert len(sent) < len(thread)
    assert tokens.count("sys") + tokens.count_messages(sent) <= 8000 * 0.9


def test_a_system_prompt_over_the_cap_skips_the_backend(monkeypatch):
    seen = []
    monkeypatch.setattr(llm, "_free_backends", lambda: [
        _capped("groq", ["g"], 8000, seen), _dead("openrouter")])
    with pytest.raises(FreeTierExhausted):
        list(llm._free_stream("", "auto", "word " * 9000, _thread(1, 5)))
    assert seen == []


def test_tool_schemas_count_against_the_cap(monkeypatch):
    from stocks.llm import tokens

    thread = _thread(1, words=20)
    backends = [_capped("groq", ["g"], 1000, []), _capped("openrouter", [], 0, [])]
    base = tokens.count("sys") + tokens.count_messages(thread)
    plan = llm._free_plan(backends, "sys", thread)
    assert [b.id for b, _ in plan] == ["groq", "openrouter"]
    plan = llm._free_plan(backends, "sys", thread, extra=900 - base + 1)
    assert [b.id for b, _ in plan] == ["openrouter", "groq"]


def test_chat_model_preference_skips_non_chat_slugs():
    assert llm._pick_chat_model(
        ["whisper-large-v3", "llama-guard-4-12b", "playai-tts",
         "llama-3.1-8b-instant", "llama-4-70b-versatile"]
    ) == "llama-4-70b-versatile"
    assert llm._pick_chat_model(["whisper-large-v3", "playai-tts"]) is None
    assert llm._pick_chat_model([]) is None
    # Nothing preferred: first chat slug alphabetically, not a guard model.
    assert llm._pick_chat_model(["zeta-9", "llama-guard-x", "alpha-1"]) == "alpha-1"


def test_retired_model_detection():
    assert llm._retired_model(RuntimeError("model_not_found"))
    assert llm._retired_model(RuntimeError("The model `x` does not exist"))
    assert not llm._retired_model(RuntimeError("429 rate limited"))
    rate_limited = RuntimeError("model_not_found")
    rate_limited.status_code = 429  # status wins over the message
    assert not llm._retired_model(rate_limited)


def test_a_free_slug_gone_paid_reads_as_retired():
    went_paid = RuntimeError("Error code: 404 - This model is unavailable for "
                             "free. The paid version is available now")
    went_paid.status_code = 404
    assert llm._retired_model(went_paid)


def test_a_free_slug_no_provider_serves_reads_as_retired():
    # OpenRouter's wording once dots-3-note-preview lost its last provider
    # (prod 2026-11-21): no "model_not_found", no "unavailable for free".
    dropped = RuntimeError(
        "Error code: 404 - dots-studio/dots-3-note-preview:free is no longer "
        "available on OpenRouter: no provider serves this model anymore. See "
        "available models at https://openrouter.ai/models")
    dropped.status_code = 404
    assert llm._retired_model(dropped)


def test_the_default_free_slugs_are_none_openrouter_dropped():
    from stocks.llm import vision
    dead = {"dots-studio/dots-3-note-preview:free",
            "nvidia/nemotron-3-ultra-550b-a55b:free"}
    assert not dead & {model for _, model, _ in llm._FREE_BACKEND_DEFAULTS}
    assert not dead & set(llm._FREE_FALLBACK_MODELS.get("openrouter", ()))
    assert not dead & set(vision._FREE_VISION["openrouter"])


def test_groq_vision_slugs_are_none_it_shut_down():
    from stocks.llm import vision
    shut = {"qwen/qwen3.6-27b", "meta-llama/llama-4-scout-17b-16e-instruct"}
    assert vision._FREE_VISION["groq"]
    assert not shut & set(vision._FREE_VISION["groq"])


def test_a_free_slug_is_only_replaced_by_another_free_one(monkeypatch):
    llm._free_gone.add(("openrouter", "z-ai/glm-9:free"))
    monkeypatch.setattr("openai.OpenAI", _fake_openai(
        ["openai/gpt-9-120b", "z-ai/glm-9:free", "acme/big-120b:free"]))
    b = _FreeBackend("openrouter", "k", "gone/model:free", None)
    assert llm._live_model(b) == "acme/big-120b:free"


def test_a_fallback_gone_paid_is_dropped_for_the_process(monkeypatch):
    cfg = {"openrouter": "sk-or-x",
           "openrouter_fallback_models": "paid/now:free, still/free:free"}
    monkeypatch.setattr(llm, "_free_secrets", lambda: cfg)
    went_paid = RuntimeError("This model is unavailable for free")
    went_paid.status_code = 404
    calls = []

    def stream(api_key, model, system, messages):
        calls.append(model)
        if model != "still/free:free":
            raise went_paid
        yield "ok"

    real = llm._free_backends
    monkeypatch.setattr(llm, "_live_model", lambda b: None)
    monkeypatch.setattr(llm, "_free_backends", lambda: [
        llm._FreeBackend(b.id, b.api_key, b.model, stream, primary=b.primary)
        for b in real()])
    assert list(llm._free_stream("", "auto", "sys", [])) == ["ok"]
    assert "paid/now:free" in calls
    calls.clear()
    assert list(llm._free_stream("", "auto", "sys", [])) == ["ok"]
    assert "paid/now:free" not in calls


def test_an_empty_answer_gets_one_more_try(monkeypatch):
    calls = []

    def stream(api_key, model, system, messages):
        calls.append(model)
        if len(calls) > 1:
            yield "second time"

    monkeypatch.setattr(llm, "_free_backends", lambda: [
        _FreeBackend("openrouter", "k", "m", stream), _ok("other", ["never"])])
    assert list(llm._free_stream("", "auto", "sys", [])) == ["second time"]
    assert calls == ["m", "m"]


def test_a_413_learns_the_skew_and_retries_groq_cut_last(monkeypatch):
    # Prod 2026-10-14: groq counted 8095 for a thread we had sized under 7200.
    from stocks.llm import tokens

    seen = []
    thread = _thread(17, words=410)  # ~7100 by our count: fits, until 1.15x

    def groq(api_key, model, system, messages):
        sent = tokens.count(system) + tokens.count_messages(messages)
        seen.append(("groq", sent))
        if sent * 1.15 > 8000:
            exc = RuntimeError(f"Error code: 413 - Request too large (TPM): "
                               f"Limit 8000, Requested {int(sent * 1.15)}")
            exc.status_code = 413
            raise exc
        yield "g"

    def openrouter(api_key, model, system, messages):
        seen.append(("openrouter", len(messages)))
        raise RuntimeError("429 rate limited")
        yield

    assert 8000 / 1.15 < tokens.count("sys") + tokens.count_messages(thread) <= 7200
    monkeypatch.setattr(llm, "_free_backends", lambda: [
        _FreeBackend("groq", "k", "m", groq, tpm=8000),
        _FreeBackend("openrouter", "k", "m", openrouter)])
    assert list(llm._free_stream("", "auto", "sys", thread)) == ["g"]
    assert [who for who, _ in seen] == ["groq", "openrouter", "groq"]
    assert seen[-1][1] < seen[0][1]
    assert llm._skew_of("groq") == pytest.approx(1.15, abs=0.01)


def test_a_413_with_a_lower_limit_refits_under_that_model_s_limit(monkeypatch):
    # Prod 2026-11-16: groq caps qwen at 7000 input tokens a minute, not the
    # backend's 8000, and every refit sized to 8000 came back 413 again
    # ("Limit 7000, Requested 7116").
    from stocks.llm import tokens

    seen = []
    thread = _thread(1, words=6880)  # one long paste: cut to the token

    def groq(api_key, model, system, messages):
        sent = tokens.count(system) + tokens.count_messages(messages)
        seen.append(sent)
        if sent * 1.05 > 7000:
            exc = RuntimeError(f"Error code: 413 - Request too large (ITPM): "
                               f"Limit 7000, Requested {int(sent * 1.05)}")
            exc.status_code = 413
            raise exc
        yield "q"

    assert 7000 / 1.05 < tokens.count("sys") + tokens.count_messages(thread) <= 7200
    monkeypatch.setattr(llm, "_free_backends", lambda: [
        _FreeBackend("groq", "k", "qwen", groq, tpm=8000), _dead("openrouter")])
    assert list(llm._free_stream("", "auto", "sys", thread)) == ["q"]
    assert len(seen) == 2 and seen[-1] * 1.05 <= 7000


def test_a_second_model_s_413_on_the_same_backend_is_learned_too(monkeypatch):
    # Prod 2026-11-19 (01:16): gpt-oss-120b came back 413 ("Limit 8000"), then
    # qwen on the same groq key 413 ("Limit 7000"). The refit was booked per
    # backend, so qwen's limit was never learned and the chain ran dry.
    from stocks.llm import tokens

    seen = []
    # One paste between qwen's 7000 and the 7200 cap, by whichever count runs.
    thread = next(t for w in range(6000, 8000, 10)
                  if 7000 < tokens.count("sys")
                  + tokens.count_messages(t := _thread(1, words=w)) <= 7200)

    def gpt_oss(api_key, model, system, messages):
        sent = tokens.count(system) + tokens.count_messages(messages)
        seen.append(("gpt-oss", sent))
        if len(seen) == 1:
            exc = RuntimeError(f"Error code: 413 - Request too large (TPM): "
                               f"Limit 8000, Requested {int(sent * 1.16)}")
            exc.status_code = 413
            raise exc
        raise RuntimeError("Error code: 503 - over capacity")
        yield

    def qwen(api_key, model, system, messages):
        sent = tokens.count(system) + tokens.count_messages(messages)
        seen.append(("qwen", sent))
        if sent * 1.05 > 7000:
            exc = RuntimeError(f"Error code: 413 - Request too large (ITPM): "
                               f"Limit 7000, Requested {int(sent * 1.05)}")
            exc.status_code = 413
            raise exc
        yield "q"

    monkeypatch.setattr(llm, "_free_backends", lambda: [
        _FreeBackend("groq", "k", "gpt-oss", gpt_oss, tpm=8000),
        _FreeBackend("groq", "k", "qwen", qwen, tpm=8000, primary=False)])
    assert list(llm._free_stream("", "auto", "sys", thread)) == ["q"]
    assert seen[-1][0] == "qwen" and seen[-1][1] * 1.05 <= 7000
    assert llm._tpm_limit[("groq", "qwen")] == 7000


def test_a_fresh_process_sends_qwen_under_its_known_limit_first_time(monkeypatch):
    # Prod 2026-12-19: qwen/qwen3.8-27b's 7000 was learned per process, so the
    # first qwen call on each new instance went out sized to groq's 8000 and
    # came back 413 "(ITPM): Limit 7000, Requested 7267" (08:44 and 21:34).
    from stocks.llm import tokens

    seen = []
    thread = next(t for w in range(6000, 8000, 10)
                  if 7000 < tokens.count("sys")
                  + tokens.count_messages(t := _thread(1, words=w)) <= 7200)

    def qwen(api_key, model, system, messages):
        sent = tokens.count(system) + tokens.count_messages(messages)
        seen.append(sent)
        if sent * 1.03 > 7000:
            exc = RuntimeError(f"Error code: 413 - Request too large (ITPM): "
                               f"Limit 7000, Requested {int(sent * 1.03)}")
            exc.status_code = 413
            raise exc
        yield "q"

    monkeypatch.setattr(llm, "_free_backends", lambda: [
        _FreeBackend("groq", "k", "qwen/qwen3.8-27b", qwen, tpm=8000),
        _dead("openrouter")])
    assert list(llm._free_stream("", "auto", "sys", thread)) == ["q"]
    assert len(seen) == 1 and seen[0] * 1.03 <= 7000
    assert ("groq", "qwen/qwen3.8-27b") not in llm._tpm_limit


def test_error_mapping():
    assert llm._free_error(FreeTierExhausted()) == "chat.free_exhausted"
    assert llm._free_error(RuntimeError("anything else")) == "chat.api_error"


def test_backends_follow_fixed_order_and_model_override(monkeypatch):
    # Chain order comes from _FREE_BACKEND_DEFAULTS, not secrets order; extra
    # non-backend keys (daily_cap) are ignored; "<id>_model" overrides.
    monkeypatch.setattr(
        llm,
        "_free_secrets",
        lambda: {"openrouter": "sk-or-x", "groq": "gsk-x",
                 "groq_model": "qwen-32b", "daily_cap": 5},
    )
    got = llm._free_backends()
    assert [b.id for b in got][:2] == ["groq", "openrouter"]
    assert got[0].model == "qwen-32b"
    assert got[1].model == "nvidia/nemotron-3.5-super-vl:free"


def test_cloudflare_joins_last_with_its_account_in_the_url(monkeypatch):
    # The account id is part of Workers AI's base URL: no id, no backend; with
    # it the backend closes the chain, gpt-oss-120b first and -20b behind it.
    cfg = {"groq": "gsk-x", "openrouter": "sk-or-x", "cloudflare": "cfut-x"}
    monkeypatch.setattr(llm, "_free_secrets", lambda: dict(cfg))
    assert "cloudflare" not in [b.id for b in llm._free_backends()]

    cfg["cloudflare_account"] = " abc123 "
    got = llm._free_backends()
    cf = [b for b in got if b.id == "cloudflare"]
    assert got[-1].id == "cloudflare"
    assert [b.model for b in cf] == ["@cf/openai/gpt-oss-120b",
                                     "@cf/openai/gpt-oss-20b"]
    assert all(b.base_url == "https://api.cloudflare.com/client/v4/accounts/"
                             "abc123/ai/v1" for b in cf)


def test_cloudflare_account_has_an_env_overlay(monkeypatch):
    monkeypatch.setenv("FREE_LLM_CLOUDFLARE_ACCOUNT", "envacct")
    assert llm._free_secrets()["cloudflare_account"] == "envacct"


def test_blank_keys_are_skipped(monkeypatch):
    monkeypatch.setattr(llm, "_free_secrets", lambda: {"groq": "  ", "openrouter": ""})
    assert llm._free_backends() == []


def test_free_provider_registration(monkeypatch):
    p = llm.PROVIDERS["free"]
    assert p.needs_key is False
    assert p.default_model == "auto"

    monkeypatch.setattr(llm, "_free_backends", lambda: [])
    assert not p.available()
    assert llm.default_provider_id() == llm.DEFAULT_PROVIDER

    monkeypatch.setattr(llm, "_free_backends", lambda: [_ok("groq", ["x"])])
    assert p.available()
    assert llm.default_provider_id() == "free"


# --------------------------------------------- global cap across restarts


@pytest.fixture
def global_counter(tmp_path, monkeypatch):
    """A fresh persisted counter, isolated from the real data dir."""
    patch_engine(monkeypatch, "GLOBAL_FREE_FILE", tmp_path / "free_llm_global.json")
    patch_engine(monkeypatch, "_global_free", {"day": "", "used": 0})
    patch_engine(monkeypatch, "_global_free_loaded", False)
    monkeypatch.setattr(storage, "enabled", lambda: False)
    return engine.GLOBAL_FREE_FILE


def _restart(monkeypatch):
    """What a Cloud Run recycle does: same file, empty process memory."""
    patch_engine(monkeypatch, "_global_free", {"day": "", "used": 0})
    patch_engine(monkeypatch, "_global_free_loaded", False)


def test_the_global_spend_is_written_down(global_counter, monkeypatch):
    patch_engine(monkeypatch, "free_global_daily_cap", lambda: 5)
    assert engine._spend_global_free()
    saved = json.loads(global_counter.read_text())
    assert saved["used"] == 1 and saved["day"] == time.strftime("%Y-%m-%d")


def test_a_restart_does_not_hand_out_the_days_budget_again(global_counter,
                                                           monkeypatch):
    # The lever an abuser leans on: a recycle is free to provoke, and an
    # in-memory counter reissues the whole cap on every one of them.
    patch_engine(monkeypatch, "free_global_daily_cap", lambda: 3)
    for _ in range(3):
        assert engine._spend_global_free()
    assert not engine._spend_global_free()

    _restart(monkeypatch)
    assert not engine._spend_global_free()


def test_yesterdays_count_does_not_carry_over(global_counter, monkeypatch):
    patch_engine(monkeypatch, "free_global_daily_cap", lambda: 2)
    global_counter.write_text(json.dumps({"day": "2000-01-01", "used": 999}))
    assert engine._spend_global_free()


def test_an_unreadable_counter_errs_generous(global_counter, monkeypatch):
    # A cost guard, not a ledger: a read hiccup must not deny the free tier to
    # everyone for the rest of the day.
    patch_engine(monkeypatch, "free_global_daily_cap", lambda: 2)
    global_counter.write_text("{not json")
    assert engine._spend_global_free()


def test_an_unwritable_counter_still_counts_in_memory(global_counter, monkeypatch):
    # A counter that cannot be saved is a counter that forgets across
    # restarts, not one that stops counting inside this process.
    patch_engine(monkeypatch, "free_global_daily_cap", lambda: 2)
    blocked = global_counter.parent / "a-file"
    blocked.write_text("not a directory")
    patch_engine(monkeypatch, "GLOBAL_FREE_FILE", blocked / "counter.json")
    assert engine._spend_global_free()
    assert engine._spend_global_free()
    assert not engine._spend_global_free()  # the cap still holds


def test_the_file_is_read_once_per_process(global_counter, monkeypatch):
    patch_engine(monkeypatch, "free_global_daily_cap", lambda: 10)
    reads = []
    real = Path.read_text
    monkeypatch.setattr(Path, "read_text",
                        lambda self, *a, **kw: reads.append(self) or real(self, *a, **kw))
    for _ in range(3):
        engine._spend_global_free()
    assert sum(1 for r in reads if r == global_counter) <= 1


# ------------------------------------------------- what one bad minute leaves


def _http(status, text):
    exc = RuntimeError(text)
    exc.status_code = status
    return exc


def test_the_sdk_never_sits_out_a_rate_limit_inside_the_chain(monkeypatch):
    # Prod 2026-12-29 23:44: the SDK's own retry slept the 46 s groq's 429
    # asked for, inside `create()`, where no first-word deadline can cut it.
    # 76 such waits in the week, 1 to 46 s each.
    made = []

    class _Client:
        def __init__(self, **kw):
            made.append(kw)
            raise RuntimeError("no network")

    monkeypatch.setattr("openai.OpenAI", _Client)
    monkeypatch.setattr(llm, "_free_secrets", lambda: {"groq": "gsk-x"})
    with pytest.raises(FreeTierExhausted):
        list(llm._free_stream("", "auto", "sys", []))
    assert made and all(kw["max_retries"] == 0 for kw in made)


def test_a_learned_skew_is_forgotten_after_a_while(monkeypatch):
    # Prod 2026-12-30: one PDF page of figures counted 1.54x over at 00:45,
    # and at 02:15 groq was still passed over for prompts that fit it.
    now = [1000.0]
    monkeypatch.setattr(llm.time, "monotonic", lambda: now[0])
    b = _FreeBackend("groq", "k", "m", lambda *a: iter(()), tpm=8000)
    assert llm._learn_skew(b, _http(413, "Limit 8000, Requested 8956"), 5816)
    assert llm._tpm_cap(b) < 4700
    now[0] += llm._SKEW_TTL_S - 1
    assert llm._tpm_cap(b) < 4700
    now[0] += 2
    assert llm._tpm_cap(b) == 7200
    # And a smaller one learned afterwards is not held to the old peak.
    assert llm._learn_skew(b, _http(413, "Limit 8000, Requested 8800"), 8000)
    assert llm._tpm_cap(b) == int(7200 / 1.1)


# ------------------------------------------------- a caller that has left


def _thinking_forever(clock, bid="groq", step=5.0):
    """Never writes; each frame moves the chain's clocks `step` seconds."""
    def stream(api_key, model, system, messages):
        while True:
            clock[0] += step
            yield llm.Idle()

    return _FreeBackend(bid, "k", f"m-{bid}", stream)


def test_a_read_past_its_time_asks_no_further_model_and_pages_nobody(monkeypatch):
    clock, logged, asked = [0.0], [], []
    monkeypatch.setattr(llm, "_clock", lambda: clock[0])
    monkeypatch.setattr(llm, "_free_slow", {})
    for level in ("event", "warn", "error"):
        monkeypatch.setattr(llm.obs, level, lambda name, *a, _l=level, **kw:
                            logged.append((_l, name)))

    def answers(api_key, model, system, messages):
        asked.append(model)
        yield "late"

    monkeypatch.setattr(llm, "_free_backends", lambda: [
        _thinking_forever(clock), _FreeBackend("openrouter", "k", "o", answers)])
    with llm.give_up_after(12), pytest.raises(FreeTierExhausted):
        list(llm._free_stream("", "auto", "sys", []))
    assert clock[0] <= 20 and asked == []
    assert ("event", "llm.free.given_up") in logged
    assert not [x for x in logged if x[0] == "error"]
    # Cut by the caller's clock, not its own: the model is not marked slow.
    assert llm._free_slow == {}


def test_the_last_model_gets_no_three_minutes_from_a_caller_that_left(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(llm, "_clock", lambda: clock[0])
    monkeypatch.setattr(llm, "_free_slow", {})
    monkeypatch.setattr(llm, "_free_backends", lambda: [_thinking_forever(clock)])
    with llm.give_up_after(30), pytest.raises(FreeTierExhausted):
        list(llm._free_stream("", "auto", "sys", []))
    assert clock[0] <= 40
