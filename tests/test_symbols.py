"""Worldwide symbol search — payload shaping and the failure contract.

Fixture payloads, no network: every test monkeypatches the module's get_json.
"""

import json
import time

import pytest

from stocks.data import symbols
from stocks.data.symbols import search_symbols


def quote(sym, short, *, long=None, exch="", qtype="EQUITY"):
    return {
        "symbol": sym,
        "shortname": short,
        "longname": long,
        "exchDisp": exch,
        "quoteType": qtype,
    }


# Every venue Yahoo quotes Mips AB on, spelled the way each one prints it.
MIPS = [
    quote("MIPS.ST", "Mips AB", long="Mips AB (publ)", exch="Stockholm"),
    quote("MPZAF", "MIPS AB", long="Mips AB (publ)", exch="OTC Markets"),
    quote(
        "7M1.F",
        "Mips AB                       N",
        long="Mips AB (publ)",
        exch="Frankfurt",
    ),
    quote("SE0009216278.SG", "MIPS AB O.N.", exch="Stuttgart"),
    quote("0RNQ.IL", "MIPS AB MIPS ORD SHS", long="Mips AB (publ)", exch="London"),
    quote("MIPS=F", "Mips futures", exch="CME", qtype="FUTURE"),
]


@pytest.fixture(autouse=True)
def reset_cooldown(monkeypatch):
    """Each test starts un-throttled — the cooldown is module state."""
    monkeypatch.setattr(symbols, "_blocked_until", 0.0)


def serve(monkeypatch, quotes, spy=None):
    def fake(url, **kw):
        if spy is not None:
            spy.append(url)
        return {"quotes": quotes}

    monkeypatch.setattr(symbols, "get_json", fake)


def test_collapses_every_venue_of_one_issuer(monkeypatch):
    serve(monkeypatch, MIPS)
    # Yahoo's own ranking puts the primary listing first, and that is the line
    # worth keeping: deepest history, native currency.
    assert search_symbols("mips") == [("MIPS.ST", "Mips AB (publ)", "Stockholm")]


# Yahoo's answer to "santander", in its order: New York first.
SANTANDER = [
    quote("SAN", "Banco Santander SA", long="Banco Santander, S.A.", exch="NYSE"),
    quote(
        "SAN.MC",
        "BANCO SANTANDER S.A.",
        long="Banco Santander, S.A.",
        exch="Madrid Stock Exchange CATS",
    ),
    quote("BSBR", "Banco Santander Brasil SA", exch="NYSE"),
    quote("BSD2.F", "BCO SANTANDER", long="Banco Santander, S.A.", exch="Frankfurt"),
    quote("BNC.L", "BANCO SANTANDER SA", long="Banco Santander, S.A.", exch="London"),
]


def test_a_share_keeps_its_other_lines_beside_the_row_that_stands_for_it(monkeypatch):
    """New York led and Madrid was dropped as its duplicate, so the line a
    European reader holds was nowhere in the answer."""
    serve(monkeypatch, SANTANDER)
    assert [(row[0], row[2], row[4]) for row in symbols.search_lines("santander")] == [
        ("SAN", "NYSE", ""),
        ("SAN.MC", "Madrid", "SAN"),
        ("BNC.L", "London", "SAN"),
        ("BSBR", "NYSE", ""),
    ]


def test_a_floor_is_never_one_of_a_shares_lines(monkeypatch):
    serve(monkeypatch, SANTANDER)
    assert "BSD2.F" not in [row[0] for row in symbols.search_lines("santander")]


def test_the_list_of_issuers_is_what_it_was(monkeypatch):
    """Chat and the sector screen name companies: one row each, as before."""
    serve(monkeypatch, SANTANDER)
    assert [t for t, _, _ in search_symbols("santander")] == ["SAN", "BSBR"]


def test_a_funds_share_classes_are_not_lines_of_it(monkeypatch):
    serve(
        monkeypatch,
        [
            quote("0P0000A.F", "", long="Pictet-Security P EUR", qtype="MUTUALFUND"),
            quote("0P0000B.F", "", long="Pictet-Security P EUR Acc", qtype="MUTUALFUND"),
        ],
    )
    assert [row[0] for row in symbols.search_lines("pictet security")] == ["0P0000A.F"]


def test_the_readers_exchanges_follow_the_currency_and_leave_the_floors_out():
    euro = symbols.venues_in("eur")
    assert ".MC" in euro and ".DE" in euro
    assert not set(euro) & {".F", ".SG", ".MU"}
    assert symbols.venues_in("USD") == ()
    assert symbols.venues_in("") == ()


def test_skips_non_tradable_quote_types(monkeypatch):
    serve(monkeypatch, [MIPS[-1]])  # the future alone
    assert search_symbols("mips") == []


def test_prefers_longname_and_cleans_padding(monkeypatch):
    serve(monkeypatch, [MIPS[2]])  # Frankfurt line, column-padded shortname
    assert search_symbols("mips") == [("7M1.F", "Mips AB (publ)", "Frankfurt")]


def test_falls_back_to_shortname_when_longname_missing(monkeypatch):
    serve(monkeypatch, [quote("NVDX", "T-Rex 2X Long NVIDIA", exch="BATS")])
    assert search_symbols("nvidia") == [("NVDX", "T-Rex 2X Long NVIDIA", "BATS")]


def test_short_prefix_does_not_swallow_a_different_issuer(monkeypatch):
    # "ASML" is under the dedup floor, so it must not absorb "ASML Group".
    serve(
        monkeypatch,
        [
            quote("1ASML.MI", "ASML", exch="Milan"),
            quote("ASMLG", "ASML Group", exch="NASDAQ"),
        ],
    )
    assert [t for t, _, _ in search_symbols("asml")] == ["1ASML.MI", "ASMLG"]


def test_honours_limit(monkeypatch):
    serve(
        monkeypatch,
        [quote(f"T{i}", f"Company Number {i}", exch="NYSE") for i in range(10)],
    )
    assert len(search_symbols("company", limit=3)) == 3


def test_query_below_min_length_never_calls_out(monkeypatch):
    spy = []
    serve(monkeypatch, MIPS, spy=spy)
    assert search_symbols("mi") == []
    assert spy == []


def test_failure_is_empty_then_silent(monkeypatch):
    """A rejection degrades the picker instead of raising, and stops retrying.

    Yahoo throttles by IP; hammering it once per keystroke after the first 429
    only deepens the block, so the cooldown must hold off the next call.
    """
    calls = []

    def boom(url, **kw):
        calls.append(url)
        raise OSError("429")

    monkeypatch.setattr(symbols, "get_json", boom)
    assert search_symbols("mips") == []
    assert search_symbols("mips") == []
    assert len(calls) == 1


# ------------------------------------------------------------------ ISINs


@pytest.fixture
def isin_cache(tmp_path, monkeypatch):
    """Fresh disk cache and per-process memos for the ISIN resolver."""
    path = tmp_path / "isin_symbols.json"
    monkeypatch.setattr(symbols, "ISIN_CACHE", path)
    monkeypatch.setattr(symbols, "_isin_memo", None)
    monkeypatch.setattr(symbols, "_isin_misses", set())
    return path


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("US81762P1021", True),
        ("us81762p1021", True),  # a ledger label arrives upper-cased, but still
        ("NL0010273215", True),
        ("NOW", False),
        ("BRK-B", False),
        ("US81762P102", False),  # eleven characters
        ("", False),
    ],
)
def test_is_isin(label, expected):
    assert symbols.is_isin(label) is expected


def test_isin_resolves_and_caches_to_disk(monkeypatch, isin_cache):
    spy = []
    serve(monkeypatch, [quote("NOW", "ServiceNow, Inc.", exch="NYSE")], spy=spy)
    assert symbols.symbol_for_isin("US81762P1021") == "NOW"
    assert symbols.symbol_for_isin("US81762P1021") == "NOW"
    assert len(spy) == 1  # the second read came off the cache
    assert json.loads(isin_cache.read_text()) == {"US81762P1021": "NOW"}


def test_isin_cache_survives_a_new_process(monkeypatch, isin_cache):
    isin_cache.write_text(json.dumps({"US81762P1021": "NOW"}))
    spy = []
    serve(monkeypatch, [], spy=spy)
    assert symbols.symbol_for_isin("US81762P1021") == "NOW"
    assert spy == []


def test_us_isin_prefers_the_bare_us_listing(monkeypatch, isin_cache):
    # Yahoo answers a US ISIN with whatever venue ranks first, often a German
    # line ("9PDA.SG"); the home listing is the one the app can price.
    serve(
        monkeypatch,
        [
            quote("9PDA.SG", "PDD Holdings Inc. (ADRs)", exch="Stuttgart"),
            quote("PDD", "PDD Holdings Inc", exch="NASDAQ"),
        ],
    )
    assert symbols.symbol_for_isin("US7223041028") == "PDD"


def test_foreign_isin_keeps_its_local_venue(monkeypatch, isin_cache):
    serve(monkeypatch, [quote("ASML.AS", "ASML Holding N.V.", exch="Amsterdam")])
    assert symbols.symbol_for_isin("NL0010273215") == "ASML.AS"


def test_unresolved_isin_is_none_and_not_cached_to_disk(monkeypatch, isin_cache):
    spy = []
    serve(monkeypatch, [], spy=spy)
    assert symbols.symbol_for_isin("XX0000000000") is None
    assert symbols.symbol_for_isin("XX0000000000") is None
    assert len(spy) == 1  # the miss is remembered for the process…
    assert not isin_cache.exists()  # …but never written down: Yahoo may be down


def test_non_isin_never_calls_out(monkeypatch, isin_cache):
    spy = []
    serve(monkeypatch, MIPS, spy=spy)
    assert symbols.symbol_for_isin("NOW") is None
    assert spy == []


def test_search_keeps_each_rows_quote_type(monkeypatch):
    """The match already says what the row is; the search box's label
    (asset_kind.cached) reads it from here instead of looking it up."""
    from stocks.data import funds

    serve(monkeypatch, MIPS)
    search_symbols("mips")
    assert funds.quote_type("MIPS.ST", fetch=False) == "EQUITY"
    # A row the search drops is not one it vouches for.
    assert funds.quote_type("MIPS=F", fetch=False) is None


# ------------------------------------------------------ bare broker codes


def serve_by_query(monkeypatch, answers, spy=None):
    """Answer each search with the rows for its `q`, nothing for the rest."""
    from urllib.parse import parse_qs, urlparse

    def fake(url, **kw):
        query = parse_qs(urlparse(url).query).get("q", [""])[0]
        if spy is not None:
            spy.append(query)
        return {"quotes": answers.get(query, [])}

    monkeypatch.setattr(symbols, "get_json", fake)


def test_a_bare_eur_code_lands_on_its_xetra_line(monkeypatch):
    # The search for "SIE" ranks Siemens Energy first; only the exact code on
    # a EUR venue counts, and of those XETRA beats Frankfurt.
    serve_by_query(
        monkeypatch,
        {
            "SIE": [
                quote("ENR.DE", "SIEMENS ENERGY AG", exch="XETRA"),
                quote("SIE.F", "SIEMENS AG", exch="Frankfurt"),
                quote("SIE.DE", "SIEMENS AG", exch="XETRA"),
                quote("SIEGY", "Siemens AG ADR", exch="OTC"),
            ]
        },
    )
    assert symbols.symbol_for_code("SIE", "EUR") == "SIE.DE"


def test_a_code_the_bare_search_never_lists_is_asked_by_name(monkeypatch):
    # Yahoo answers "BOY" with Boyd Gaming and La-Z-Boy; "BOY.DE" it knows.
    spy = []
    serve_by_query(
        monkeypatch,
        {
            "BOY": [quote("BYD", "Boyd Gaming"), quote("BOY.L", "Bodycote plc")],
            "BOY.DE": [quote("BOY.DE", "BANCO BILBAO VIZCAYA ARGENTARIA", exch="XETRA")],
        },
        spy=spy,
    )
    assert symbols.symbol_for_code("BOY", "EUR") == "BOY.DE"
    assert spy == ["BOY", "BOY.DE"]


def test_the_trade_currency_picks_the_venues(monkeypatch):
    serve_by_query(
        monkeypatch,
        {
            "BOY": [
                quote("BOY.DE", "BANCO BILBAO VIZCAYA ARGENTARIA", exch="XETRA"),
                quote("BOY.L", "Bodycote plc", exch="LSE"),
            ]
        },
    )
    assert symbols.symbol_for_code("BOY", "GBP") == "BOY.L"


def test_a_currency_with_no_venues_is_never_searched(monkeypatch):
    # In USD a bare code already is the listing: nothing to look for.
    spy = []
    serve_by_query(monkeypatch, {}, spy=spy)
    assert symbols.symbol_for_code("ZZZQX", "USD") is None
    assert symbols.symbol_for_code("US81762P1021", "EUR") is None  # no ISINs
    assert spy == []


def test_a_resolved_code_is_cached_for_the_price_path(monkeypatch):
    spy = []
    serve_by_query(monkeypatch, {"SIE": [quote("SIE.DE", "SIEMENS AG")]}, spy=spy)
    assert symbols.symbol_for_code("SIE", "EUR") == "SIE.DE"
    assert symbols.symbol_for_code("SIE", "EUR") == "SIE.DE"
    assert spy == ["SIE"]
    assert json.loads(symbols.CODE_CACHE.read_text()) == {"SIE": "SIE.DE"}

    # A new process reads it back — and the price path has no currency to
    # search with, so the map is all it gets.
    monkeypatch.setattr(symbols, "_code_memo", None)
    assert symbols.code_symbol("sie") == "SIE.DE"


def test_a_miss_is_remembered_for_the_process_only(monkeypatch):
    spy = []
    serve_by_query(monkeypatch, {}, spy=spy)
    assert symbols.symbol_for_code("ZZZQX", "EUR") is None
    assert symbols.symbol_for_code("ZZZQX", "EUR") is None
    assert spy == ["ZZZQX", "ZZZQX.DE", "ZZZQX.PA", "ZZZQX.F"]
    assert not symbols.CODE_CACHE.exists()


def test_a_home_exchange_beats_a_german_regional_floor(monkeypatch):
    # Philips trades in Amsterdam; Frankfurt only mirrors it.
    serve_by_query(
        monkeypatch,
        {
            "PHIA": [
                quote("PHIA.F", "KONINKLIJKE PHILIPS", exch="Frankfurt"),
                quote("PHIA.AS", "KONINKLIJKE PHILIPS", exch="Amsterdam"),
            ]
        },
    )
    assert symbols.symbol_for_code("PHIA", "EUR") == "PHIA.AS"


@pytest.mark.parametrize(
    ("code", "currency", "wanted"),
    [
        ("BT.A", "GBP", "BT-A.L"),  # LSE share class after a dot
        ("VOLV B", "SEK", "VOLV-B.ST"),  # Nordic share class after a space
        ("BRK.B", "USD", "BRK-B"),  # US class: Yahoo spells it with a dash
        ("700", "HKD", "0700.HK"),  # HK codes are four digits on Yahoo
    ],
)
def test_a_code_is_spelled_the_way_yahoo_spells_it(monkeypatch, code, currency, wanted):
    # The search is asked for Yahoo's spelling, not the broker's.
    serve_by_query(monkeypatch, {wanted.split(".")[0]: [quote(wanted, "Some Co")]})
    assert symbols.symbol_for_code(code, currency) == wanted
    assert symbols.code_symbol(code) == wanted  # cached under the ledger label


@pytest.mark.parametrize(
    ("code", "currency", "wanted"),
    [
        ("LLOY", "GBX", "LLOY.L"),  # pence are still London
        ("005930", "KRW", "005930.KS"),
        ("PETR4", "BRL", "PETR4.SA"),
        ("D05", "SGD", "D05.SI"),
    ],
)
def test_every_quoted_currency_has_venues(monkeypatch, code, currency, wanted):
    serve_by_query(monkeypatch, {code: [quote(wanted, "Some Co")]})
    assert symbols.symbol_for_code(code, currency) == wanted


def test_a_two_letter_code_is_still_searched(monkeypatch):
    # The search box ignores queries under three letters; a broker code of
    # two (BP, 5) is a whole ticker, not a prefix.
    serve_by_query(monkeypatch, {"BP": [quote("BP.L", "BP PLC", exch="LSE")]})
    assert symbols.symbol_for_code("BP", "GBP") == "BP.L"


def test_a_plain_usd_code_is_never_searched(monkeypatch):
    spy = []
    serve_by_query(monkeypatch, {}, spy=spy)
    assert symbols.symbol_for_code("AAPL", "USD") is None
    assert spy == []


def test_a_miss_while_throttled_is_not_a_miss(monkeypatch):
    serve_by_query(monkeypatch, {})
    monkeypatch.setattr(symbols, "_blocked_until", time.monotonic() + 60)
    assert symbols.symbol_for_code("SIE", "EUR") is None
    assert "SIE" not in symbols._code_misses


# ------------------------------------------- past the German regional floors
#
# Revolut's MEQA is Merlin Properties, which Madrid quotes as MRL.MC; a search
# for "MEQA" only ever finds the Frankfurt mirror, MEQA.F.

MERLIN_FLOOR = quote(
    "MEQA.F",
    "MERLIN PROP. SOCIMI",
    long="Merlin Properties SOCIMI, S.A.",
    exch="Frankfurt",
)
MERLIN_HOME = quote(
    "MRL.MC",
    "MERLIN PROPERTIES",
    long="Merlin Properties SOCIMI, S.A.",
    exch="Madrid",
)


def floored(code, symbol):
    symbols._code_memo = {code: symbol}


def test_a_floor_answer_moves_to_the_line_of_the_statements_isin(monkeypatch, isin_cache):
    spy = []
    serve_by_query(monkeypatch, {"ES0105025003": [MERLIN_HOME]}, spy=spy)
    floored("MEQA", "MEQA.F")
    assert symbols.symbol_for_code("MEQA", "EUR", isin="ES0105025003") == "MRL.MC"
    assert json.loads(symbols.CODE_CACHE.read_text()) == {"MEQA": "MRL.MC"}
    assert symbols.symbol_for_code("MEQA", "EUR", isin="ES0105025003") == "MRL.MC"
    assert spy == ["ES0105025003"], "an ISIN needs no code search and no price"


def test_an_isin_line_off_the_trade_currencys_venues_is_not_taken(
    monkeypatch, isin_cache
):
    # Yahoo answers Vanguard's All-World ISIN with London's dollar line; the
    # statement bought it in euros, on XETRA.
    serve_by_query(
        monkeypatch,
        {
            "IE00BK5BQT80": [quote("VWRA.L", "Vanguard FTSE All-World", exch="LSE")],
            "VWCE": [quote("VWCE.DE", "Vanguard FTSE All-World", exch="XETRA")],
        },
    )
    assert symbols.symbol_for_code("VWCE", "EUR", isin="IE00BK5BQT80") == "VWCE.DE"


def test_without_an_isin_the_floors_name_is_searched_and_the_price_decides(
    monkeypatch,
):
    spy, vetted = [], []
    serve_by_query(
        monkeypatch,
        {
            "MEQA": [MERLIN_FLOOR],
            "Merlin Properties": [
                quote("MEQA.SG", "MERLIN PROPERTIES", exch="Stuttgart"),
                MERLIN_HOME,
            ],
        },
        spy=spy,
    )

    def vet(symbol):
        vetted.append(symbol)
        return symbol == "MRL.MC"

    assert symbols.symbol_for_code("MEQA", "EUR", vet=vet) == "MRL.MC"
    assert vetted == ["MRL.MC"], "another floor is never a candidate"
    assert symbols.code_symbol("MEQA") == "MRL.MC"
    assert "Merlin Properties" in spy


def test_a_name_is_not_an_identity(monkeypatch):
    """Grifols' class B shares are "Grifols" too, at two thirds of the price:
    the line the price disowns is passed over, and a dollar ADR is never one
    of the candidates."""
    vetted = []
    serve_by_query(
        monkeypatch,
        {
            "OZTA": [quote("OZTA.F", "GRIFOLS SA A EO 0,25", long="Grifols, S.A.")],
            "Grifols": [
                quote("GRFS", "Grifols, S.A.", exch="NASDAQ"),
                quote("GRF-P.MC", "GRIFOLS SA", long="Grifols, S.A."),
                quote("GRF.MC", "GRIFOLS SA", long="Grifols, S.A."),
            ],
        },
    )

    def vet(symbol):
        vetted.append(symbol)
        return symbol == "GRF.MC"

    assert symbols.symbol_for_code("OZTA", "EUR", vet=vet) == "GRF.MC"
    assert vetted == ["GRF-P.MC", "GRF.MC"]


def test_the_floor_stays_when_no_home_line_closed_near_the_fills(monkeypatch):
    spy = []
    serve_by_query(
        monkeypatch,
        {
            "MEQA": [MERLIN_FLOOR],
            "Merlin Properties": [MERLIN_HOME],
        },
        spy=spy,
    )
    floored("MEQA", "MEQA.F")
    assert symbols.symbol_for_code("MEQA", "EUR", vet=lambda s: False) == "MEQA.F"
    asked = len(spy)
    # A verdict: the next statement does not search again this process.
    assert symbols.symbol_for_code("MEQA", "EUR", vet=lambda s: False) == "MEQA.F"
    assert len(spy) == asked


def test_a_price_that_could_not_be_had_leaves_the_question_open(monkeypatch):
    spy = []
    serve_by_query(
        monkeypatch,
        {
            "MEQA": [MERLIN_FLOOR],
            "Merlin Properties": [MERLIN_HOME],
        },
        spy=spy,
    )
    floored("MEQA", "MEQA.F")
    assert symbols.symbol_for_code("MEQA", "EUR", vet=lambda s: None) == "MEQA.F"
    asked = len(spy)
    assert symbols.symbol_for_code("MEQA", "EUR", vet=lambda s: True) == "MRL.MC"
    assert len(spy) > asked


def test_a_cached_floor_is_left_alone_with_nothing_to_go_on(monkeypatch):
    # The price path asks with the code alone: it gets the map, never a search.
    spy = []
    serve_by_query(monkeypatch, {}, spy=spy)
    floored("MEQA", "MEQA.F")
    assert symbols.symbol_for_code("MEQA", "EUR") == "MEQA.F"
    assert spy == []


def test_a_home_line_is_never_asked_again(monkeypatch, isin_cache):
    spy = []
    serve_by_query(monkeypatch, {}, spy=spy)
    floored("SIE", "SIE.DE")
    assert (
        symbols.symbol_for_code("SIE", "EUR", isin="DE0007236101", vet=lambda s: True)
        == "SIE.DE"
    )
    assert spy == []


@pytest.mark.parametrize(
    ("name", "issuer"),
    [
        ("Merlin Properties SOCIMI, S.A.", "Merlin Properties"),
        ("GRIFOLS SA A EO 0,25", "GRIFOLS"),
        ("Banco Bilbao Vizcaya Argentaria, S.A.", "Banco Bilbao Vizcaya Argentaria"),
        ("Anheuser-Busch InBev SA/NV", "Anheuser-Busch InBev"),
        ("A2A S.p.A.", ""),  # too little left to search for
        ("", ""),
    ],
)
def test_the_issuers_name_is_what_comes_before_its_legal_form(name, issuer):
    assert symbols._issuer(name) == issuer


# ------------------------------------------------ a line the reader names


def test_the_lines_a_name_finds_are_its_currencys_with_the_floors_last(monkeypatch):
    serve_by_query(
        monkeypatch,
        {
            "Merlin": [
                MERLIN_FLOOR,
                quote("MRPRF", "MERLIN PROPERTIES", exch="OTC Markets"),
                MERLIN_HOME,
                quote("MRL.MC", "dup", exch="Madrid"),
                quote("MERL.PA", "a fund", exch="Paris", qtype="MUTUALFUND"),
            ]
        },
    )
    assert symbols.lines_for("Merlin", "EUR") == [
        ("MRL.MC", "Merlin Properties SOCIMI, S.A.", "Madrid"),
        ("MEQA.F", "Merlin Properties SOCIMI, S.A.", "Frankfurt"),
    ]
    assert symbols.lines_for("Merlin", "USD") == [
        ("MRPRF", "MERLIN PROPERTIES", "OTC Markets"),
    ]
    assert symbols.lines_for("Merlin", "XXX") == []
    assert not symbols.CODE_CACHE.exists()  # candidates, not answers


def test_a_line_is_on_a_currencys_venues_by_its_suffix():
    assert symbols.on_venues("MRL.MC", "EUR")
    assert symbols.on_venues("mrl.mc", "eur")
    assert not symbols.on_venues("MRL", "EUR")
    assert symbols.on_venues("AAPL", "USD")
    assert not symbols.on_venues("MRL.MC", "USD")
    assert not symbols.on_venues("", "USD")


def test_a_remembered_line_is_the_codes_answer_for_good(monkeypatch):
    spy = []
    serve_by_query(monkeypatch, {}, spy=spy)
    symbols._code_misses.add("MEQA")
    symbols.remember_code("meqa", "mrl.mc")
    assert symbols.code_symbol("MEQA") == "MRL.MC"
    assert symbols.symbol_for_code("MEQA", "EUR", vet=lambda symbol: True) == "MRL.MC"
    assert spy == []  # a pick is not put back to the search
    assert json.loads(symbols.CODE_CACHE.read_text()) == {"MEQA": "MRL.MC"}


# ------------------------------------- a code Yahoo quotes, in another currency


def test_the_listings_put_the_searchs_own_venues_first(monkeypatch):
    # Yahoo ranks "SAN" to Sanofi and lists Santander nowhere; Madrid still
    # has to be on the list, by name, for the price to decide.
    serve_by_query(
        monkeypatch,
        {
            "SAN": [
                quote("SAN", "Santander ADR", exch="NYSE"),
                quote("SAN.PA", "SANOFI", exch="Paris"),
                quote("SAN.L", "Santander plc", exch="LSE"),
            ]
        },
    )
    found = symbols.listings_for_code("SAN", "EUR", limit=6)
    assert found[0] == "SAN.PA"
    assert "SAN.MC" in found
    assert "SAN" not in found and "SAN.L" not in found  # not euro lines
    assert len(found) == 6


def test_a_listing_search_is_never_the_price_paths_answer(monkeypatch):
    # The dollar rows of "ALV" are still Autoliv: nothing global is written.
    spy = []
    serve_by_query(monkeypatch, {"ALV": [quote("ALV.DE", "ALLIANZ SE")]}, spy=spy)
    assert symbols.listings_for_code("ALV", "EUR")[0] == "ALV.DE"
    assert symbols.listings_for_code("alv", "eur")[0] == "ALV.DE"
    assert spy == ["ALV"]  # remembered per (code, currency)
    assert not symbols.CODE_CACHE.exists()
    assert symbols.code_symbol("ALV") is None


def test_a_listing_search_while_throttled_is_asked_again(monkeypatch):
    spy = []
    serve_by_query(monkeypatch, {}, spy=spy)
    monkeypatch.setattr(symbols, "_blocked_until", time.monotonic() + 60)
    symbols.listings_for_code("ALV", "EUR")
    symbols.listings_for_code("ALV", "EUR")
    assert ("ALV", "EUR") not in symbols._listings_memo


def test_a_currency_with_no_venues_has_no_listings(monkeypatch):
    spy = []
    serve_by_query(monkeypatch, {}, spy=spy)
    assert symbols.listings_for_code("AAPL", "USD") == []
    assert symbols.listings_for_code("US81762P1021", "EUR") == []
    assert symbols.venue_symbols("700", "HKD") == ["0700.HK"]
    assert spy == []


def test_resolve_reads_the_codes_the_search_placed(monkeypatch):
    from stocks.data import fetch

    monkeypatch.setattr(fetch, "ticker_aliases", lambda: {"RCF": "TEP.PA"})
    monkeypatch.setattr(symbols, "_code_memo", {"SIE": "SIE.DE", "RCF": "RCF.DE"})
    assert fetch.resolve("sie") == "SIE.DE"
    assert fetch.resolve("RCF") == "TEP.PA"  # the hand-written alias wins
    assert fetch.resolve("AAPL") == "AAPL"


def test_us_isin_with_only_foreign_lines_finds_its_home_by_name(monkeypatch, isin_cache):
    # Trip.com's ADR: the ISIN search lists Mexico and Stuttgart, never TCOM,
    # and the peso line fails the book's dollar fills. Its name finds TCOM.
    serve_by_query(
        monkeypatch,
        {
            "US89677Q1076": [
                quote("TCOMN.MX", "TRIP COM GROUP LTD", long="Trip.com Group Limited"),
                quote("US89677Q1076.SG", "Trip.com Group Ltd. (ADRs)"),
            ],
            "Trip.com Group Limited": [
                quote("TCOM", "Trip.com Group Limited", exch="NASDAQ"),
                quote("9961.HK", "TRIP.COM-S"),
            ],
        },
    )
    assert symbols.symbol_for_isin("US89677Q1076") == "TCOM"


def test_us_isin_name_search_never_lands_on_another_issuer(monkeypatch, isin_cache):
    serve_by_query(
        monkeypatch,
        {
            "US89677Q1076": [
                quote("TCOMN.MX", "TRIP COM GROUP LTD", long="Trip.com Group Limited"),
            ],
            "Trip.com Group Limited": [quote("TRIP", "Tripadvisor, Inc.")],
        },
    )
    # "tripadvisor" is not "trip": the ISIN's own first line stands.
    assert symbols.symbol_for_isin("US89677Q1076") == "TCOMN.MX"


def test_a_coins_pair_is_never_a_brokers_code(monkeypatch):
    """AVAX-EUR was searched for and kept as an exchange-traded note's line."""
    monkeypatch.setattr(symbols, "_load_code_cache", lambda: {"AVAX-EUR": "AVAX-EUR.PA"})
    monkeypatch.setattr(symbols, "_quotes", lambda *a, **k: pytest.fail("searched"))
    assert symbols.code_symbol("AVAX-EUR") is None
    assert symbols.symbol_for_code("AVAX-EUR", "EUR") is None


# ------------------------------------------- what an unplaced code could be


def _yahoo(monkeypatch, answers):
    """A search that answers only the queries in `answers`; returns the asked."""
    asked = []

    def get_json(url, timeout):
        import urllib.parse

        query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["q"][0]
        asked.append(query)
        return {
            "quotes": [
                {"symbol": s, "quoteType": "EQUITY", "longname": n, "exchDisp": ""}
                for s, n in answers.get(query, [])
            ]
        }

    monkeypatch.setattr(symbols, "get_json", get_json)
    monkeypatch.setattr(symbols, "_blocked_until", 0.0)
    return asked


SOLARIA = "Solaria Energía y Medio Ambiente, S.A."


def test_a_code_its_broker_numbered_is_offered_the_issuers_own_line(monkeypatch):
    _yahoo(
        monkeypatch,
        {
            "AOR.DE": [("AOR.DE", SOLARIA)],
            "Solaria Energia y Medio Ambiente": [("AOR.SG", SOLARIA)],
            "Solaria": [("SLR.MC", SOLARIA), ("SOL.MI", "Solaris SpA")],
        },
    )
    found = symbols.guesses("AOR1", "EUR")
    assert [g.symbol for g in found] == ["SLR.MC", "AOR.DE", "AOR.SG"]
    assert {g.basis for g in found} == {"code"}


def test_the_printed_name_is_tried_before_the_code(monkeypatch):
    asked = _yahoo(monkeypatch, {"TELEFONICA": [("TEF.MC", "Telefónica, S.A.")]})
    found = symbols.guesses("QQQQ", "EUR", name="TELEFONICA SA")
    assert [(g.symbol, g.basis) for g in found] == [("TEF.MC", "name")]
    assert asked[0] == "TELEFONICA"


def test_nothing_is_guessed_for_a_currency_with_no_venues(monkeypatch):
    asked = _yahoo(monkeypatch, {})
    assert symbols.guesses("AOR1", "XXX") == []
    assert asked == []


def test_a_search_goes_out_without_accents(monkeypatch):
    """Yahoo finds nothing for "Línea Directa" as a Spaniard types it."""
    asked = _yahoo(monkeypatch, {"Linea Directa": [("LDA.MC", "Línea Directa")]})
    assert [r[0] for r in symbols.lines_for("Línea Directa", "EUR")] == ["LDA.MC"]
    assert asked == ["Linea Directa"]
    assert symbols._plain("Société Møller 日本ガス") == "Societe Møller 日本ガス"


def test_a_printed_name_ranks_the_company_over_its_namesakes(monkeypatch):
    _yahoo(
        monkeypatch,
        {"APPLE": [("APLE", "Apple Hospitality REIT, Inc."), ("AAPL", "Apple Inc.")]},
    )
    found = symbols.lines_named("APPLE INC", "USD")
    assert [line[0] for line in found] == ["AAPL", "APLE"]
    assert found[0][3] > 0.9 > found[1][3]
