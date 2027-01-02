"""Each broker's export, read the way an upload is: every reader in turn.

A parser's own tests call it directly, so they cannot see the file going to
the wrong reader before it. These can.
"""

from __future__ import annotations

import pytest

from stocks.portfolio import autodetect, platforms
from tests import import_samples as samples


def _of(items):
    return pytest.mark.parametrize("sample", items, ids=samples.name)


@_of(samples.ALL)
def test_a_brokers_export_is_read_by_its_own_parser(sample):
    found = autodetect.read(sample.filename, sample.data)
    assert found.platform == sample.platform
    assert found.result.transactions


@_of(samples.ALL)
def test_no_strict_parser_takes_another_brokers_export(sample):
    """The cascade stops at the first reader with rows, or that closes the
    file, so one that does either to a foreign export hides its real reader."""
    ext = sample.filename.rpartition(".")[2]
    others = [p for p in platforms.PLATFORMS
              if p.key != sample.platform and p.key not in autodetect._LOOSE
              and ext in p.file_types]
    took = []
    for other in others:
        try:
            result = other.parse(sample.filename, sample.data)
        except Exception:  # noqa: BLE001 — choking on it is declining it
            continue
        if result.transactions or result.final:
            took.append(other.key)
    assert took == []


@_of(samples.REAL)
def test_every_line_is_booked_or_left_out_with_a_reason(sample):
    result = autodetect.read(sample.filename, sample.data).result
    booked = {(t.action, t.ticker, t.quantity or 0.0, t.currency)
              for t in result.transactions}
    assert booked == sample.books
    assert len(result.transactions) + len(result.skipped) == sample.lines
    assert all(s["reason"] for s in result.skipped)


@_of(samples.ALL)
def test_no_trade_comes_without_shares_or_a_price(sample):
    result = autodetect.read(sample.filename, sample.data).result
    trades = [t for t in result.transactions if t.action in ("buy", "sell")]
    assert all(t.quantity > 0 and t.price > 0 for t in trades)


def test_every_platform_has_a_sample():
    """A new importer comes with a file of its own here."""
    assert {s.platform for s in samples.ALL} == {p.key for p in platforms.PLATFORMS}
