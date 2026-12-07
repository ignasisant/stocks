from datetime import date

from stocks import loaders
from stocks.api.routes import ticker as route
from stocks.data.edgar import CurrentReport
from stocks.data.news import Headline


def test_both_sides_are_links_and_one_failing_leaves_the_other(monkeypatch):
    monkeypatch.setattr(
        loaders,
        "news_feed",
        lambda t: [Headline("T", "P", date(2026, 12, 1), "http://x")],
    )

    def boom(t):
        raise RuntimeError("sec down")

    monkeypatch.setattr(loaders, "current_reports", boom)
    got = route.news_feed("AAPL")
    assert [h.url for h in got.headlines] == ["http://x"]
    assert got.filings == []


def test_filings_carry_item_codes(monkeypatch):
    monkeypatch.setattr(loaders, "news_feed", lambda t: [])
    monkeypatch.setattr(
        loaders,
        "current_reports",
        lambda t: [
            CurrentReport("8-K", date(2026, 11, 20), ("2.02", "9.01"), "http://s")
        ],
    )
    got = route.news_feed("AAPL")
    assert (
        got.filings[0].items == ["2.02", "9.01"] and got.filings[0].filed == "2026-11-20"
    )


def test_a_long_headline_is_cut_at_a_word_not_in_one():
    from stocks.data import news

    long = "Microsoft " + "word " * 60 + "ends"
    cut = news._cut(long)
    assert len(cut) <= news.TITLE_CHARS
    assert cut.endswith("word…")
    assert news._cut("Microsoft short") == "Microsoft short"
