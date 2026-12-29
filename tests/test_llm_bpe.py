"""bpe: the compact o200k_base counter says what tiktoken says, in less memory."""

import base64
import tracemalloc
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from stocks.llm import bpe, tokens

WEB = Path(bpe.__file__).parents[1] / "web"


@pytest.fixture(scope="module")
def pair():
    """(ours, tiktoken's), or a skip where the BPE file cannot be had."""
    tiktoken = pytest.importorskip("tiktoken")
    try:
        return bpe.load(), tiktoken.get_encoding("o200k_base")
    except Exception as exc:  # offline, no cached file
        pytest.skip(f"no o200k_base file: {type(exc).__name__}")


def _same(pair, text: str) -> None:
    ours, theirs = pair
    ids = theirs.encode(text, disallowed_special=())
    assert ours.count(text) == len(ids)
    for keep in {0, 1, len(ids) // 2, len(ids)}:
        assert ours.head(text, keep) == theirs.decode(ids[:keep])


def test_the_split_pattern_is_the_encodings_own(pair):
    assert pair[1]._pat_str == bpe.PATTERN


@pytest.mark.parametrize(
    "text",
    [
        "",
        "¿Cuánto llevo ganado con ASML.AS este año?",
        "| AAPL | 1.234,50 € | +3,2 % |\n" * 40,
        "DON'T we'll L’année’s",
        "<|endoftext|> and more",
        "日本語のテキスト 한국어 العربية 👩‍👩‍👧 \u200b",
        "\n\n\n  \n x" + " " * 77,
        "-" * 200,
        "a lone \ud800 surrogate",
    ],
)
def test_counts_and_cuts_as_tiktoken_does(pair, text):
    _same(pair, text)


def test_counts_what_the_assistant_really_sends(pair):
    files = [*sorted((WEB / "knowledge").glob("*.md"))[:6],
             *sorted((WEB / "skills").glob("*.md"))[:6]]
    assert files
    for file in files:
        _same(pair, file.read_text())


# Characters this Python's Unicode table knows. A code point assigned later is
# a letter to whichever library has the newer table and nothing to the other,
# so the two split around it differently (`bpe` docstring).
_ASSIGNED = st.characters(exclude_categories=["Cn"])


@settings(max_examples=150, deadline=None)
@given(text=st.text(_ASSIGNED, max_size=60))
def test_any_text_counts_the_same(pair, text):
    _same(pair, text)


@given(char=st.characters(categories=["Cn"]), text=st.text(_ASSIGNED, max_size=20))
@settings(max_examples=150, deadline=None)
def test_a_character_newer_than_the_tables_costs_a_token_at_most(pair, char, text):
    ours, theirs = pair
    for whole in (char + text, text + char + "/A"):
        real = len(theirs.encode(whole, disallowed_special=()))
        assert abs(ours.count(whole) - real) <= 1


def test_a_run_with_no_break_is_cut_not_quadratic(pair):
    ours, theirs = pair
    blob = base64.b64encode(bytes(range(256)) * 60, altchars=b"xy").decode()
    said, real = ours.count(blob), len(theirs.encode(blob))
    assert real <= said <= real * 1.02 + 1


def test_the_vocabulary_is_a_few_mb(pair):
    """What the module is for: tiktoken's own tables are ~70 MB resident."""
    del pair  # only for its skip
    tracemalloc.start()
    try:
        before = tracemalloc.get_traced_memory()[0]
        held = bpe.load()
        grown = tracemalloc.get_traced_memory()[0] - before
    finally:
        tracemalloc.stop()
    assert held.count("hola") >= 1
    assert grown < 6 * 1024 * 1024


def test_the_app_never_builds_tiktokens_tables(pair, monkeypatch):
    import tiktoken

    def refuse(name):
        raise AssertionError(f"built {name}")

    monkeypatch.setattr(tiktoken, "get_encoding", refuse)
    tokens._encoder.cache_clear()
    assert isinstance(tokens._encoder(), bpe.Bpe)
    assert tokens.count("hola") == pair[0].count("hola")


def test_a_broken_file_is_refused():
    with pytest.raises(ValueError):
        bpe.Bpe(b"")
    with pytest.raises(ValueError):
        bpe.Bpe(b"YQ== 0\nYQ== 1\n")  # one hash, two ranks


def test_fit_counts_each_message_once(monkeypatch):
    asked: list[str] = []
    monkeypatch.setattr(tokens, "count", lambda t: asked.append(t) or len(t))
    thread = [{"role": "user" if i % 2 == 0 else "assistant", "content": f"{i:03d}" * 10}
              for i in range(41)]
    kept = tokens.fit(thread, system="s", budget=101)
    assert kept == thread[-1:]  # two more would fit, but not from a user turn
    assert sum(len(m["content"]) + tokens._MSG_OVERHEAD for m in kept) <= 100
    assert len(asked) == len(thread) + 1
