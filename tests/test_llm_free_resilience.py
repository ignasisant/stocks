"""Free chain under load (prod 2026-10-06): short 429 waits, 402 memory,
OpenRouter's model list, tool results kept under a TPM cap. No network."""

from types import SimpleNamespace

import pytest

import stocks.llm as llm
from stocks.llm import FreeTierExhausted, ToolSpec, _FreeBackend


class _HttpError(Exception):
    def __init__(self, status, msg):
        super().__init__(msg)
        self.status_code = status


_GROQ_429 = ("Rate limit reached for model `openai/gpt-oss-120b` (TPM): Limit "
             "8000, Used 2953, Requested 5262. Please try again in {}.")


def _ok(bid, chunks):
    def stream(api_key, model, system, messages):
        yield from chunks

    return _FreeBackend(bid, f"key-{bid}", f"model-{bid}", stream)


def _dead(bid, exc):
    def stream(api_key, model, system, messages):
        raise exc
        yield  # unreachable; makes this a generator like the real backends

    return _FreeBackend(bid, f"key-{bid}", f"model-{bid}", stream)


@pytest.fixture(autouse=True)
def slept(monkeypatch):
    waits = []
    monkeypatch.setattr(llm, "_sleep", waits.append)
    monkeypatch.setattr(llm, "_free_dead", set())
    monkeypatch.setattr(llm, "_free_resting", {})
    monkeypatch.setattr(llm, "_free_slow", {})
    monkeypatch.setattr(llm, "_free_spent", {})
    monkeypatch.setattr(llm, "_free_missing", {})
    return waits


def test_short_wait_parses_the_retry_after_the_backend_names():
    def err(t, status=429):
        return _HttpError(status, _GROQ_429.format(t))

    assert llm._short_wait(err("1.6125s")) == pytest.approx(1.8625)
    assert llm._short_wait(err("307.5ms")) == pytest.approx(0.5575)
    assert llm._short_wait(err("7.9s")) is None  # past the bound: next backend
    assert llm._short_wait(err("6m7.3s")) is None
    assert llm._short_wait(err("1s", status=500)) is None
    assert llm._short_wait(RuntimeError("nothing")) is None
    assert llm._retry_after(err("6m7.3s")) == pytest.approx(367.3)


def test_a_short_rate_limit_is_waited_out_on_the_same_backend(monkeypatch, slept):
    calls = []

    def stream(api_key, model, system, messages):
        calls.append(model)
        if len(calls) == 1:
            raise _HttpError(429, _GROQ_429.format("1.6s"))
        yield "ok"

    monkeypatch.setattr(llm, "_free_backends", lambda: [
        _FreeBackend("groq", "k", "m", stream), _ok("openrouter", ["x"])])
    assert list(llm._free_stream("", "auto", "sys", [])) == ["ok"]
    assert calls == ["m", "m"] and len(slept) == 1


def test_a_long_rate_limit_moves_on_without_sleeping(monkeypatch, slept):
    monkeypatch.setattr(llm, "_free_backends", lambda: [
        _dead("groq", _HttpError(429, _GROQ_429.format("21s"))),
        _ok("openrouter", ["x"])])
    assert list(llm._free_stream("", "auto", "sys", [])) == ["x"]
    assert slept == []


def test_a_long_rate_limit_rests_the_backend_until_the_wait_it_named(
        monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(llm.time, "monotonic", lambda: now[0])
    calls = []

    def groq(api_key, model, system, messages):
        calls.append("groq")
        if len(calls) == 1:
            raise _HttpError(429, _GROQ_429.format("20s"))
        yield "g"

    monkeypatch.setattr(llm, "_free_backends", lambda: [
        _FreeBackend("groq", "k", "m", groq), _ok("openrouter", ["x"])])
    assert list(llm._free_stream("", "auto", "sys", [])) == ["x"]
    # Inside the window the next turn goes straight to the next backend...
    assert list(llm._free_stream("", "auto", "sys", [])) == ["x"]
    assert calls == ["groq"]
    # ...and once it lifts, groq answers again.
    now[0] += 21
    assert list(llm._free_stream("", "auto", "sys", [])) == ["g"]
    assert calls == ["groq", "groq"]


def test_a_rate_limited_model_leaves_the_backends_next_model_awake(monkeypatch):
    """groq counts tokens per model: its 120b waiting a minute says nothing
    about its qwen, which used to rest with it (ERR-03, triage 2026-11-05)."""
    calls = []

    def groq(api_key, model, system, messages):
        calls.append(model)
        if model == "gpt-oss-120b":
            raise _HttpError(429, _GROQ_429.format("40s"))
        yield model

    monkeypatch.setattr(llm, "_free_backends", lambda: [
        _FreeBackend("groq", "k", "gpt-oss-120b", groq),
        _FreeBackend("groq", "k", "qwen3.8-27b", groq, primary=False),
        _ok("openrouter", ["x"])])
    assert list(llm._free_stream("", "auto", "sys", [])) == ["qwen3.8-27b"]
    # The next turn skips the resting model, not the backend.
    assert list(llm._free_stream("", "auto", "sys", [])) == ["qwen3.8-27b"]
    assert calls == ["gpt-oss-120b", "qwen3.8-27b", "qwen3.8-27b"]


def test_a_resting_backend_is_still_tried_when_it_is_the_last_awake(
        monkeypatch):
    monkeypatch.setattr(llm, "_free_resting",
                        {("groq", "model-groq"): float("inf")})
    monkeypatch.setattr(llm, "_free_backends", lambda: [_ok("groq", ["g"])])
    assert list(llm._free_stream("", "auto", "sys", [])) == ["g"]


def test_the_wait_is_taken_once_per_backend(monkeypatch, slept):
    monkeypatch.setattr(llm, "_free_backends", lambda: [
        _dead("groq", _HttpError(429, _GROQ_429.format("1s")))])
    with pytest.raises(FreeTierExhausted):
        list(llm._free_stream("", "auto", "sys", []))
    assert len(slept) == 1


def test_a_402_marks_the_backend_dead_for_the_process(monkeypatch):
    secrets = {"groq": "g", "openrouter": "o"}
    monkeypatch.setattr(llm, "_free_secrets", lambda: dict(secrets))
    monkeypatch.setattr(llm, "_free_backends", lambda: [
        _dead("groq", _HttpError(402, "payment_required")),
        _ok("openrouter", ["x"])])
    assert list(llm._free_stream("", "auto", "sys", [])) == ["x"]
    assert "groq" in llm._free_dead
    monkeypatch.undo()
    monkeypatch.setattr(llm, "_free_dead", {"groq"})
    monkeypatch.setattr(llm, "_free_secrets", lambda: dict(secrets))
    assert {b.id for b in llm._free_backends()} == {"openrouter"}


def test_openrouter_falls_to_its_next_model_when_the_first_is_overloaded(monkeypatch):
    monkeypatch.setattr(llm, "_free_secrets", lambda: {
        "openrouter": "o", "openrouter_fallback_models": "next:free"})
    got = llm._free_backends()
    assert got[0].model == "nvidia/nemotron-3.5-super-vl:free"
    assert len(got) >= 2 and not got[1].primary

    seen = []

    def stream(api_key, model, system, messages):
        seen.append(model)
        if model == got[0].model:
            raise _HttpError(503, "Upstream error from Nvidia: overloaded")
        yield "ok"

    chain = [_FreeBackend("openrouter", "o", b.model, stream, primary=b.primary)
             for b in got]
    monkeypatch.setattr(llm, "_free_backends", lambda: chain)
    assert list(llm._free_stream("", "auto", "sys", [])) == ["ok"]
    assert seen == [got[0].model, got[1].model]
    assert "openrouter" not in llm._free_live_model


_PROVIDER_404 = "Error code: 404 - Provider returned error"  # as prod logged it


def _refusing(seen, bid="openrouter"):
    def stream(api_key, model, system, messages):
        seen.append(model)
        raise _HttpError(404, _PROVIDER_404)
        yield

    return _FreeBackend(bid, "k", f"model-{bid}", stream)


def test_a_model_its_host_refuses_is_not_asked_again_every_turn(monkeypatch):
    # prod 2026-12-24/28: nemotron-3-ultra, still listed, 39 times in four days.
    seen = []
    b = _refusing(seen)
    monkeypatch.setattr(llm, "_free_backends", lambda: [b, _ok("cloudflare", ["ok"])])
    for _ in range(3):
        assert list(llm._free_stream("", "auto", "sys", [])) == ["ok"]
    assert seen == [b.model]
    assert (b.id, b.model) not in llm._free_gone  # still listed: not retired

    now = llm.time.monotonic()
    monkeypatch.setattr(llm.time, "monotonic", lambda: now + llm._MISSING_REST_S + 1)
    assert list(llm._free_stream("", "auto", "sys", [])) == ["ok"]
    assert seen == [b.model] * 2  # an hour later it gets another chance


def test_a_refused_model_is_still_tried_when_nobody_else_is_left(monkeypatch):
    seen = []
    monkeypatch.setattr(llm, "_free_backends", lambda: [_refusing(seen)])
    for _ in range(2):
        with pytest.raises(FreeTierExhausted) as err:
            list(llm._free_stream("", "auto", "sys", []))
        # Nothing says when it is back, so no countdown is promised.
        assert not isinstance(err.value, llm.FreeTierBusy)
    assert len(seen) == 2


def test_the_tool_loop_rests_a_refused_model_too(monkeypatch):
    tried = []

    def tools(base_url, **kw):
        def run(key, model, *a, **k):
            tried.append(model)
            if model == "model-openrouter":
                raise _HttpError(404, _PROVIDER_404)
            return "done"
        return run

    monkeypatch.setattr(llm, "_openai_compat_tools", tools)
    monkeypatch.setattr(llm, "_free_backends", lambda: [
        _refusing([]), _ok("cloudflare", [])])
    for _ in range(2):
        assert llm._free_tools("", "", "sys", [], [], None, 3) == "done"
    assert tried == ["model-openrouter", "model-cloudflare", "model-cloudflare"]


def test_fallback_models_are_configurable(monkeypatch):
    monkeypatch.setattr(llm, "_free_secrets", lambda: {
        "openrouter": "o", "openrouter_fallback_models": "a:free, b:free,"})
    assert [b.model for b in llm._free_backends()][1:] == ["a:free", "b:free"]


def test_a_backend_that_streams_nothing_counts_as_failed(monkeypatch):
    monkeypatch.setattr(llm, "_free_backends", lambda: [
        _ok("groq", []), _ok("openrouter", ["x"])])
    assert list(llm._free_stream("", "auto", "sys", [])) == ["x"]


def test_tool_loop_retries_a_short_rate_limit_once(monkeypatch, slept):
    calls = []

    def backend(base_url, **_opts):
        def run(*a, **kw):
            calls.append(1)
            if len(calls) == 1:
                raise _HttpError(429, _GROQ_429.format("2s"))
            return llm.ToolRun("DONE", [])
        return run

    monkeypatch.setattr(llm, "_openai_compat_tools", backend)
    monkeypatch.setattr(llm, "_free_backends", lambda: [
        _FreeBackend("groq", "k", "m", None, "u")])
    run = llm._free_tools("", "", "sys", [], [], lambda *a: "", 2)
    assert run.text == "DONE" and len(calls) == 2 and len(slept) == 1


def test_tool_results_are_squeezed_to_the_backends_cap():
    from stocks.llm import tokens

    convo = [{"role": "system", "content": "sys"},
             {"role": "user", "content": "q"},
             {"role": "tool", "tool_call_id": "1", "content": "word " * 9000},
             {"role": "tool", "tool_call_id": "2", "content": "short"}]
    assert tokens.count_messages(convo) > 7000
    llm._squeeze_tool_results(convo, 7000)
    assert tokens.count_messages(convo) <= 7000
    assert convo[3]["content"] == "short" and convo[0]["content"] == "sys"


class _Clock:
    """`llm._clock`, moved forward by hand by the stream."""

    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def _thinking(bid, clock, seconds, then=("late",)):
    """A backend that sends reasoning frames for `seconds`, then text."""

    def stream(api_key, model, system, messages):
        for _ in range(int(seconds)):
            clock.now += 1
            yield llm.Idle()
        yield from then

    return _FreeBackend(bid, f"key-{bid}", f"model-{bid}", stream)


def test_a_model_still_thinking_past_the_deadline_gives_way(monkeypatch):
    # prod 2026-10-28: nemotron-3-ultra reasoned 59-242 s before a word while
    # dots-3 answered in 5 s. Reasoning frames keep httpx's read timeout alive.
    clock = _Clock()
    monkeypatch.setattr(llm, "_clock", clock)
    monkeypatch.setattr(llm, "_free_backends", lambda: [
        _thinking("openrouter", clock, 300), _ok("groq", ["fast"])])

    assert "".join(llm._free_stream("", "", "sys", [])) == "fast"
    assert clock.now == pytest.approx(llm._FIRST_TEXT_S + 1)
    # and it sits out the next turns rather than costing each one 20 s
    assert llm._slow(_FreeBackend("openrouter", "k", "model-openrouter", None))


def test_a_caller_nobody_watches_gives_a_slow_model_longer(monkeypatch):
    # prod 2026-11-17/18: the scheduled cards groq's cap sent to OpenRouter
    # were cut at 20 s each, while its free models answer at a median 27 s,
    # and the chain ran dry every night (llm.free.exhausted).
    clock = _Clock()
    monkeypatch.setattr(llm, "_clock", clock)
    monkeypatch.setattr(llm, "_free_backends", lambda: [
        _thinking("openrouter", clock, 30, then=("card",)), _ok("groq", ["x"])])

    with llm.patient():
        assert "".join(llm._free_stream("", "", "sys", [])) == "card"
    assert not llm._free_slow


def test_a_patient_caller_still_moves_past_a_model_that_never_writes(monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(llm, "_clock", clock)
    monkeypatch.setattr(llm, "_free_backends", lambda: [
        _thinking("openrouter", clock, 300), _ok("groq", ["fast"])])

    with llm.patient():
        assert "".join(llm._free_stream("", "", "sys", [])) == "fast"
    assert clock.now == pytest.approx(llm._PATIENT_FIRST_TEXT_S + 1)


def test_thinking_frames_never_reach_the_reader(monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(llm, "_clock", clock)
    monkeypatch.setattr(llm, "_free_backends", lambda: [
        _thinking("openrouter", clock, 5, then=("a", "b")), _ok("groq", ["x"])])

    chunks = list(llm._free_stream("", "", "sys", []))
    assert chunks == ["a", "b"]
    assert not llm._free_slow


def test_the_last_model_left_may_think_longer(monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(llm, "_clock", clock)
    monkeypatch.setattr(llm, "_free_backends", lambda: [
        _thinking("openrouter", clock, 150)])

    assert "".join(llm._free_stream("", "", "sys", [])) == "late"


def test_the_last_model_left_still_stops_once_every_caller_has_gone(monkeypatch):
    # prod 2026-11-03: nemotron-3.5-lightning wrote its first word at 585 s,
    # in a worker thread whose caller had timed out minutes before.
    clock = _Clock()
    monkeypatch.setattr(llm, "_clock", clock)
    monkeypatch.setattr(llm, "_free_backends", lambda: [
        _thinking("openrouter", clock, 585)])

    with pytest.raises(FreeTierExhausted):
        "".join(llm._free_stream("", "", "sys", []))
    assert clock.now == pytest.approx(llm._LAST_FIRST_TEXT_S + 1)


def test_a_model_that_only_thinks_is_no_answer(monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(llm, "_clock", clock)
    monkeypatch.setattr(llm, "_free_backends", lambda: [
        _thinking("openrouter", clock, 3, then=()), _ok("groq", ["x"])])

    assert "".join(llm._free_stream("", "", "sys", [])) == "x"


def _watch(monkeypatch):
    warned = []
    monkeypatch.setattr(llm.obs, "warn", lambda name, **kw: warned.append((name, kw)))
    return warned


def test_a_model_writing_one_line_over_and_over_is_stopped(monkeypatch):
    """Prod 2026-11-10: one line of reasoning 850 times, 226k characters."""
    line = "The user is questioning the daily move shown in the card. Let me check.\n"
    sent = []

    def stream(api_key, model, system, messages):
        for _ in range(1000):
            sent.append(line)
            yield from (line[:30], line[30:])

    monkeypatch.setattr(llm, "_free_backends", lambda: [
        _FreeBackend("openrouter", "k", "nemotron", stream)])
    warned = _watch(monkeypatch)
    out = list(llm._free_stream("", "auto", "sys", []))
    assert "".join(out) == line * 2
    assert isinstance(out[-1], llm.Cut)
    assert len(sent) == 2  # the host's stream was closed, not drained
    assert warned == [("llm.free.degenerate", {
        "backend": "openrouter", "model": "nemotron", "why": "loop",
        "chars": 2 * len(line), "duration_ms": warned[0][1]["duration_ms"]})]


def test_an_answer_past_the_paid_room_is_cut(monkeypatch):
    words = [f"word {i} " for i in range(30_000)]  # no line ever repeats
    monkeypatch.setattr(llm, "_free_backends", lambda: [_ok("groq", words)])
    warned = _watch(monkeypatch)
    out = list(llm._free_stream("", "auto", "sys", []))
    assert isinstance(out[-1], llm.Cut)
    assert llm._MAX_ANSWER_CHARS < len("".join(out)) < llm._MAX_ANSWER_CHARS + 20
    assert warned[0][1]["why"] == "size"


def test_short_repeated_lines_are_prose_not_a_loop(monkeypatch):
    table = ["| a | b |\n", "|---|---|\n", "|---|---|\n", "- yes\n", "- yes\n", "end"]
    monkeypatch.setattr(llm, "_free_backends", lambda: [_ok("groq", table)])
    warned = _watch(monkeypatch)
    assert "".join(llm._free_stream("", "auto", "sys", [])) == "".join(table)
    assert not [w for w in warned if w[0] == "llm.free.degenerate"]


# ------------------------------------------------- tool loop across models


class _Scripted:
    """An OpenAI client whose replies, or raised errors, come from a script."""

    def __init__(self, *script):
        from types import SimpleNamespace

        self.script, self.sent = list(script), []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kw):
        from types import SimpleNamespace

        self.sent.append(kw)
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        call = None
        if step == "tool":
            call = [SimpleNamespace(id="c1", type="function", function=SimpleNamespace(
                name="get_quotes", arguments="{}"))]
        msg = SimpleNamespace(
            content=None if call else step, tool_calls=call,
            model_dump=lambda **_: {"role": "assistant", "content": None})
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)])


def _tool_loop(monkeypatch, client, *models):
    import openai

    monkeypatch.setattr(openai, "OpenAI", lambda **kw: client)
    monkeypatch.setattr(llm, "_free_gone", set())
    monkeypatch.setattr(llm, "_free_backends", lambda: [
        _FreeBackend("groq", "k", m, None, "u", primary=i == 0)
        for i, m in enumerate(models)])
    tools = [ToolSpec("get_quotes", "quotes", {"type": "object", "properties": {}})]
    return llm._free_tools("", "", "sys", [{"role": "user", "content": "q"}],
                           tools, lambda n, a: "quoted", 3)


def test_a_round_groq_rate_limits_goes_on_with_its_next_model(monkeypatch, slept):
    """A deep turn sat out six 10-36 s waits on gpt-oss-120b while qwen, counted
    apart, was idle (prod 2026-11-10, 205 s). The rounds already run stay."""
    client = _Scripted("tool", _HttpError(429, _GROQ_429.format("36s")), "DONE")
    run = _tool_loop(monkeypatch, client, "gpt-oss-120b", "qwen3.8-27b")
    assert run.text == "DONE" and slept == []
    assert [kw["model"] for kw in client.sent] == [
        "gpt-oss-120b", "gpt-oss-120b", "qwen3.8-27b"]
    assert client.sent[2]["messages"][-1] == {
        "role": "tool", "tool_call_id": "c1", "content": "quoted"}
    assert ("groq", "gpt-oss-120b") in llm._free_resting


def test_with_no_model_awake_a_round_sits_out_the_wait_once(monkeypatch, slept):
    client = _Scripted("tool", _HttpError(429, _GROQ_429.format("20s")), "DONE")
    run = _tool_loop(monkeypatch, client, "gpt-oss-120b")
    assert run.text == "DONE" and slept == [pytest.approx(20.25)]
    assert len(client.sent) == 3


def test_a_short_rate_limit_in_a_round_waits_on_the_same_model(monkeypatch, slept):
    client = _Scripted("tool", _HttpError(429, _GROQ_429.format("2s")), "DONE")
    run = _tool_loop(monkeypatch, client, "gpt-oss-120b", "qwen3.8-27b")
    assert run.text == "DONE" and slept == [pytest.approx(2.25)]
    assert [kw["model"] for kw in client.sent][-1] == "gpt-oss-120b"


def test_a_host_hiccup_in_a_round_is_asked_again_once(monkeypatch, slept):
    client = _Scripted("tool", _HttpError(503, "overloaded"),
                       _HttpError(503, "overloaded"), "DONE")
    run = _tool_loop(monkeypatch, client, "gpt-oss-120b", "qwen3.8-27b")
    # Twice down on the one model: the chain's turn, which moves to qwen.
    assert run.text == "DONE"
    assert [kw["model"] for kw in client.sent] == [
        "gpt-oss-120b", "gpt-oss-120b", "gpt-oss-120b", "qwen3.8-27b"]


# ------------------------------------------- busy for a minute vs spent today

_GROQ_TPD = ("Rate limit reached for model `openai/gpt-oss-120b` on tokens per "
             "day (TPD): Limit 200000, Used 199500, Requested 9700. Please try "
             "again in 7m12.5s.")
_OR_RPD = ("Error code: 429 - {'error': {'message': 'Rate limit exceeded: "
           "free-models-per-day. Add 10 credits to unlock 1000 free model "
           "requests per day', 'code': 429, 'metadata': {'headers': "
           "{'X-RateLimit-Limit': '50', 'X-RateLimit-Remaining': '0', "
           "'X-RateLimit-Reset': '{}'}}}}")


def test_a_per_day_limit_is_not_asked_again_even_as_the_last_awake(
        monkeypatch):
    """Resting a day's allowance 60 s had every turn ask groq first again."""
    now = [1000.0]
    monkeypatch.setattr(llm.time, "monotonic", lambda: now[0])
    calls = []

    def groq(api_key, model, system, messages):
        calls.append(model)
        raise _HttpError(429, _GROQ_TPD)
        yield

    monkeypatch.setattr(llm, "_free_backends", lambda: [
        _FreeBackend("groq", "k", "gpt-oss-120b", groq)])
    with pytest.raises(llm.FreeTierSpent):
        list(llm._free_stream("", "auto", "sys", []))
    now[0] += 120  # past the minute rest, inside the 7 m the 429 named
    with pytest.raises(llm.FreeTierSpent):
        list(llm._free_stream("", "auto", "sys", []))
    assert calls == ["gpt-oss-120b"]
    now[0] += 7 * 60
    with pytest.raises(llm.FreeTierExhausted):
        list(llm._free_stream("", "auto", "sys", []))
    assert len(calls) == 2


def test_free_spent_today_follows_the_days_marks(monkeypatch):
    """The drawer's "spent today" line: on while every model has used up its
    day, off again once the 429's wait has passed."""
    now = [1000.0]
    monkeypatch.setattr(llm.time, "monotonic", lambda: now[0])

    def groq(api_key, model, system, messages):
        raise _HttpError(429, _GROQ_TPD)
        yield

    monkeypatch.setattr(llm, "_free_backends", lambda: [
        _FreeBackend("groq", "k", "gpt-oss-120b", groq)])
    assert not llm.free_spent_today()
    with pytest.raises(llm.FreeTierSpent):
        list(llm._free_stream("", "auto", "sys", []))
    assert llm.free_spent_today()
    now[0] += 8 * 60
    assert not llm.free_spent_today()


def test_free_spent_today_is_off_without_a_chain(monkeypatch):
    monkeypatch.setattr(llm, "_free_backends", lambda: [])
    assert not llm.free_spent_today()


def test_openrouters_daily_allowance_sits_out_every_model_on_it(monkeypatch):
    import time as real_time

    reset_ms = int((real_time.time() + 3600) * 1000)
    calls = []

    def router(api_key, model, system, messages):
        calls.append(model)
        raise _HttpError(429, _OR_RPD.replace("{}", str(reset_ms)))
        yield

    monkeypatch.setattr(llm, "_free_backends", lambda: [
        _FreeBackend("openrouter", "k", "nemotron", router),
        _FreeBackend("openrouter", "k", "dots", router, primary=False),
        _ok("groq", ["g"])])
    assert list(llm._free_stream("", "auto", "sys", [])) == ["g"]
    assert calls == ["nemotron"]  # its sibling shares the account's 50 a day
    until = llm._free_spent[("openrouter", "*")] - llm.time.monotonic()
    assert 3500 < until <= 3600


def test_a_chain_dry_on_minute_limits_says_how_long_until_one_is_back(
        monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(llm.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(llm, "_free_backends", lambda: [
        _dead("groq", _HttpError(429, _GROQ_429.format("21s"))),
        _dead("openrouter", _HttpError(429, _GROQ_429.format("40s")))])
    with pytest.raises(llm.FreeTierBusy) as dry:
        list(llm._free_stream("", "auto", "sys", []))
    assert dry.value.wait == pytest.approx(21)


def test_a_chain_back_in_minutes_says_how_many(monkeypatch):
    # prod 2026-12-22: 329 s away, told to the reader as a plain error.
    now = [1000.0]
    monkeypatch.setattr(llm.time, "monotonic", lambda: now[0])
    backend = _dead("groq", _HttpError(500, "upstream broke"))
    monkeypatch.setattr(llm, "_free_backends", lambda: [backend])
    monkeypatch.setattr(llm, "_free_slow",
                        {(backend.id, backend.model): now[0] + 329})
    with pytest.raises(llm.FreeTierBusy) as dry:
        list(llm._free_stream("", "auto", "sys", []))
    assert dry.value.wait == pytest.approx(329)


def test_a_chain_dry_for_other_reasons_is_neither_busy_nor_spent(monkeypatch):
    monkeypatch.setattr(llm, "_free_backends", lambda: [
        _dead("groq", _HttpError(500, "upstream broke"))])
    with pytest.raises(FreeTierExhausted) as dry:
        list(llm._free_stream("", "auto", "sys", []))
    assert type(dry.value) is FreeTierExhausted


def test_one_model_resting_is_enough_to_call_the_chain_busy(monkeypatch):
    """The prod mix: groq over its minute while OpenRouter streams nothing or
    breaks. The model coming back is the turn's chance, not an outage."""
    now = [1000.0]
    monkeypatch.setattr(llm.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(llm, "_free_backends", lambda: [
        _dead("groq", _HttpError(429, _GROQ_429.format("21s"))),
        _dead("openrouter", _HttpError(500, "upstream broke"))])
    with pytest.raises(llm.FreeTierBusy) as dry:
        list(llm._free_stream("", "auto", "sys", []))
    assert dry.value.wait == pytest.approx(21)


def test_a_short_wait_refused_twice_still_says_when_the_model_is_back(
        monkeypatch, slept):
    now = [1000.0]
    monkeypatch.setattr(llm.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(llm, "_free_backends", lambda: [
        _dead("groq", _HttpError(429, _GROQ_429.format("3s")))])
    with pytest.raises(llm.FreeTierBusy) as dry:
        list(llm._free_stream("", "auto", "sys", []))
    assert len(slept) == 1 and dry.value.wait == pytest.approx(3)


def test_a_round_handed_to_another_model_fits_that_models_cap(monkeypatch, slept):
    """groq admits 8000 a minute but qwen's input only 7000: a deep turn moved
    from gpt-oss-120b to qwen mid-loop kept squeezing rounds to gpt-oss's cap,
    and qwen answered 413 "ITPM: Limit 7000, Requested 7003" (prod 2026-11-24)."""
    import openai

    from stocks.llm import tokens

    client = _Scripted("tool", _HttpError(429, _GROQ_429.format("36s")), "DONE")
    monkeypatch.setattr(openai, "OpenAI", lambda **kw: client)
    monkeypatch.setattr(llm, "_free_gone", set())
    monkeypatch.setattr(llm, "_tpm_skew", {})
    monkeypatch.setattr(llm, "_tpm_limit", {("groq", "qwen3.8-27b"): 7000})
    backends = [_FreeBackend("groq", "k", m, None, "u", tpm=8000, primary=i == 0)
                for i, m in enumerate(("gpt-oss-120b", "qwen3.8-27b"))]
    monkeypatch.setattr(llm, "_free_backends", lambda: backends)
    page = " ".join(f"row {i} value {i * 7}" for i in range(960))
    tools = [ToolSpec("get_quotes", "quotes", {"type": "object", "properties": {}})]
    run = llm._free_tools("", "", "sys", [{"role": "user", "content": "q"}],
                          tools, lambda n, a: page, 3)
    assert run.text == "DONE"
    to_qwen = client.sent[-1]
    assert to_qwen["model"] == "qwen3.8-27b"
    assert tokens.count_messages(to_qwen["messages"]) <= llm._tpm_cap(backends[1])


# ------------------------------------------------- how a stream ends


def _streaming(monkeypatch, *frames):
    """The OpenAI client answering with (text, finish_reason) frames."""
    import openai

    seen: list[dict] = []

    class Stream(list):
        def close(self):
            pass

    def create(**kw):
        seen.append(kw)
        return Stream(SimpleNamespace(usage=None, choices=[SimpleNamespace(
            delta=SimpleNamespace(content=text), finish_reason=why)])
            for text, why in frames)

    monkeypatch.setattr(openai, "OpenAI", lambda **kw: SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create))))
    return seen


def test_a_stream_that_closes_without_finishing_is_marked_cut(monkeypatch):
    stream = llm._openai_compat_stream("https://x")
    _streaming(monkeypatch, ("pendiente de confirma", None))
    assert isinstance(list(stream("k", "m", "s", []))[-1], llm.Cut)
    _streaming(monkeypatch, ("whole.", None), (None, "stop"))
    assert not any(isinstance(c, llm.Cut) for c in stream("k", "m", "s", []))


def test_max_tokens_is_sent_only_when_the_backend_needs_it(monkeypatch):
    seen = _streaming(monkeypatch, ("ok", "stop"))
    list(llm._openai_compat_stream("https://x")("k", "m", "s", []))
    list(llm._openai_compat_stream("https://x", max_tokens=8000)("k", "m", "s", []))
    assert "max_tokens" not in seen[0] and seen[1]["max_tokens"] == 8000
    assert llm._FREE_MAX_TOKENS["cloudflare"] >= 4000


def test_a_model_that_ran_out_before_a_word_hands_over(monkeypatch):
    """Workers AI, 256 tokens of reasoning: an empty reply is not an answer."""
    monkeypatch.setattr(llm, "_free_backends", lambda: [
        _ok("cloudflare", [llm.Idle(), llm.Cut()]), _ok("next", ["hola"])])
    assert list(llm._free_stream("", "auto", "sys", [])) == ["hola"]
