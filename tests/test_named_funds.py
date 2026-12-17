"""A fund a report names in words, placed by its printed NAV (named_funds).

Yahoo is stubbed: `search` answers a query with the family it would list,
`bars` with a few sessions of each line's NAV. Fund names are Yahoo's public
listing names; the prices are made up around them.
"""

from __future__ import annotations

import pandas as pd
import pytest

from stocks.data import named_funds as nf

FAMILY = {
    "0P0001CJXS.F": ("Caixabank Smart RV Emergente FI", 8.03),
    "0P0001CJXU.F": ("Caixabank Smart RV Japón FI", 10.19),
    "0P0001CJXN.F": ("Caixabank Smart RF Emergente FI", 7.34),
    "0P0001CJXO.F": ("Caixabank Smart RF Deuda Publica 7-10 FI", 5.766),
    "0P0001J92S.F": ("Caixabank Smart RF Deuda Pública 1-3 FI", 5.951),
    "0P0001CJXM.F": ("Caixabank Smart RF Corto Plazo FI", 6.252),
}


def _frame(close: float) -> pd.DataFrame:
    # The feed skipped the 31st, as Yahoo's did for these lines.
    days = pd.to_datetime(["2025-12-26", "2025-12-29", "2025-12-30", "2026-01-02"])
    return pd.DataFrame({"Close": [close * 0.99, close * 0.995, close, close * 1.01]},
                        index=days)


class Yahoo:
    def __init__(self, family=FAMILY, lists=None):
        self.family, self.queries, self.downloads = family, [], []
        # Which symbols each query lists; by default every query lists them all.
        self.lists = lists

    def search(self, query):
        self.queries.append(query)
        syms = self.lists(query) if self.lists else list(self.family)
        return [(s, self.family[s][0]) for s in syms]

    def bars(self, syms, period):
        self.downloads.append(list(syms))
        return {s: _frame(self.family[s][1]) for s in syms}


def _resolve(lines, yahoo):
    return nf.resolve([nf.Line(n, p, "2025-12-31") for n, p in lines],
                      search=yahoo.search, bars=yahoo.bars)


@pytest.mark.parametrize("short, full, reads", [
    ("CABK SMART RV EMER FI", "Caixabank Smart RV Emergente FI", True),
    ("CABK SMART RV JP FI", "Caixabank Smart RV Japón FI", True),
    ("CABK SMART RF CP FI", "Caixabank Smart RF Corto Plazo FI", True),
    ("CABK SMART RF DP13 FI", "Caixabank Smart RF Deuda Pública 1-3 FI", True),
    ("CABK SMART RF DP13 FI", "Caixabank Smart RF Deuda Publica 7-10 FI", False),
    ("CABK SMART RF DP710 FI", "Caixabank Smart RF Deuda Publica 7-10 FI", True),
    ("CABK SMART RF EMER FI", "Caixabank Smart RV Emergente FI", False),
    ("CABK SMART RV EMER FI", "Caixabank Smart RF Emergente FI", False),
])
def test_an_abbreviation_reads_as_its_own_fund_only(short, full, reads):
    assert nf.reads_as(short, full) is reads


def test_each_line_lands_on_the_fund_its_name_and_price_both_say():
    yahoo = Yahoo()
    found = _resolve([("CABK SMART RV EMER FI", 8.0121),
                      ("CABK SMART RF EMER FI", 7.3381),
                      ("CABK SMART RF DP13 FI", 5.9504),
                      ("CABK SMART RF DP710 FI", 5.7663)], yahoo)

    assert found == {"CABK SMART RV EMER FI": "0P0001CJXS.F",
                     "CABK SMART RF EMER FI": "0P0001CJXN.F",
                     "CABK SMART RF DP13 FI": "0P0001J92S.F",
                     "CABK SMART RF DP710 FI": "0P0001CJXO.F"}
    assert yahoo.queries == ["Caixabank SMART"], \
        "one broad search lists the family; nothing more is asked"


def test_a_price_that_does_not_match_places_nothing():
    found = _resolve([("CABK SMART RV EMER FI", 8.0121 * 1.1)], Yahoo())
    assert found == {}


def test_a_name_no_candidate_reads_as_places_nothing_even_at_its_price():
    """RF Emergente's price on a family that lists only its RV sibling."""
    family = {s: v for s, v in FAMILY.items() if s != "0P0001CJXN.F"}
    family["0P0001CJXS.F"] = ("Caixabank Smart RV Emergente FI", 7.34)
    assert _resolve([("CABK SMART RF EMER FI", 7.3381)], Yahoo(family)) == {}


def test_two_lines_that_both_read_and_both_match_place_neither():
    """Two classes of one fund a cent apart: the name cannot tell them."""
    family = {"A.F": ("Caixabank Smart RV Japón FI", 10.19),
              "B.F": ("Caixabank Smart RV Japón FI Plus", 10.20)}
    assert _resolve([("CABK SMART RV JP FI", 10.1893)], Yahoo(family)) == {}


def test_a_family_listed_seven_at_a_time_is_narrowed_by_the_next_letter():
    """Yahoo lists seven of a family; the next word's first letter finds the
    one left out, and only the lines still open ask again."""
    def lists(query):
        if query.endswith(" E"):
            return ["0P0001CJXN.F"]
        return [s for s in FAMILY if s != "0P0001CJXN.F"]

    yahoo = Yahoo(lists=lists)
    found = _resolve([("CABK SMART RF EMER FI", 7.3381),
                      ("CABK SMART RF CP FI", 6.2518)], yahoo)

    assert found == {"CABK SMART RF EMER FI": "0P0001CJXN.F",
                     "CABK SMART RF CP FI": "0P0001CJXM.F"}
    assert yahoo.queries == ["Caixabank SMART", "Caixabank SMART RF",
                             "Caixabank SMART RF E"]
    assert yahoo.downloads[1:] == [["0P0001CJXN.F"]], "each line is priced once"


def test_the_searches_are_capped(monkeypatch):
    monkeypatch.setattr(nf, "MAX_SEARCHES", 2)
    yahoo = Yahoo(lists=lambda query: [])
    assert _resolve([("CABK SMART RF EMER FI", 7.34)], yahoo) == {}
    assert len(yahoo.queries) == 2


def test_a_line_with_no_day_or_price_asks_nothing():
    yahoo = Yahoo()
    assert nf.resolve([nf.Line("CABK SMART RV EMER FI", 8.01, ""),
                       nf.Line("CABK SMART RV JP FI", 0.0, "2025-12-31")],
                      search=yahoo.search, bars=yahoo.bars) == {}
    assert yahoo.queries == []


def test_a_download_that_fails_places_nothing():
    yahoo = Yahoo()

    def refuse(syms, period):
        raise RuntimeError("429")

    assert nf.resolve([nf.Line("CABK SMART RV EMER FI", 8.0121, "2025-12-31")],
                      search=yahoo.search, bars=refuse) == {}


def test_only_the_session_nearest_the_day_counts():
    """A NAV from days earlier matching is a coincidence, not the fund: the
    26th sits 4 % under the 30th here, and a price equal to it places nothing."""
    yahoo = Yahoo()
    days = pd.to_datetime(["2025-12-26", "2025-12-30"])

    def bars(syms, period):
        return {s: pd.DataFrame({"Close": [FAMILY[s][1] * 0.96, FAMILY[s][1]]},
                                index=days) for s in syms}

    assert nf.resolve([nf.Line("CABK SMART RV JP FI", 10.19 * 0.96, "2025-12-31")],
                      search=yahoo.search, bars=bars) == {}
    assert nf.resolve([nf.Line("CABK SMART RV JP FI", 10.19, "2025-12-31")],
                      search=yahoo.search, bars=bars) == {
        "CABK SMART RV JP FI": "0P0001CJXU.F"}


def test_a_search_cooling_off_stops_the_lookup_without_a_verdict():
    """The first prefix lists the family; the next one finds Yahoo cooling
    off. What was listed is still priced, and nothing more is asked."""
    yahoo = Yahoo(lists=lambda query: [s for s in FAMILY if s != "0P0001CJXN.F"])

    def search(query):
        if len(yahoo.queries) >= 1:
            yahoo.queries.append(query)
            raise nf.Unanswered(query)
        return yahoo.search(query)

    found = nf.resolve([nf.Line("CABK SMART RF EMER FI", 7.3381, "2025-12-31"),
                        nf.Line("CABK SMART RF CP FI", 6.2518, "2025-12-31")],
                       search=search, bars=yahoo.bars)
    assert found == {"CABK SMART RF CP FI": "0P0001CJXM.F"}
    assert yahoo.queries == ["Caixabank SMART", "Caixabank SMART RF"]


def test_an_empty_search_while_yahoo_cools_off_is_unanswered(monkeypatch):
    from stocks.data import symbols

    monkeypatch.setattr(symbols, "_quotes", lambda *a, **k: [])
    monkeypatch.setattr(symbols, "reachable", lambda: False)
    with pytest.raises(nf.Unanswered):
        nf._search("Caixabank Smart RF")
    monkeypatch.setattr(symbols, "reachable", lambda: True)
    assert nf._search("Caixabank Smart RF") == []
