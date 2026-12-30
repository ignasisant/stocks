"""The win-back email: who is owed it, what it says, and that it goes out once."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta

import pytest

from stocks import accounts
from stocks.notify import mail, schedule
from stocks.notify import winback_email as wb
from stocks.portfolio import demo, failed_files, ledger
from stocks.portfolio.ledger import Transaction

TODAY = date(2027, 2, 8)
NOW = datetime(2027, 2, 8, 9, 5, tzinfo=UTC)  # 10:05 in Madrid
BASE = "https://mybrainstock.example"
LABEL = "ana_example_org_0a1b2c3d"


def ago(days: int) -> str:
    return (TODAY - timedelta(days=days)).isoformat()


@pytest.fixture
def account(tmp_path, monkeypatch):
    """A signed-in account with no book, five days quiet, and an outbox."""
    paths = accounts.paths_in(tmp_path / LABEL)
    paths.root.mkdir(parents=True)
    paths.prefs.write_text(json.dumps({
        "email": "ana@example.org", "last_seen": ago(5), "timezone": "Europe/Madrid",
        "notify_briefing": False}))
    monkeypatch.setattr(schedule, "_roster", lambda: [(LABEL, paths)])
    monkeypatch.setattr(accounts, "restore_account", lambda *a, **k: False)
    monkeypatch.setattr(failed_files, "latest", lambda user: None)
    monkeypatch.setattr(mail, "configured", lambda: True)
    monkeypatch.setattr(wb, "public_origin", lambda: BASE)
    return paths


@pytest.fixture
def outbox(monkeypatch):
    sent: list[dict] = []
    answers: list[mail.Sent] = []

    def send(to, subject, html, text, **kw):
        sent.append({"to": to, "subject": subject, "html": html, "text": text, **kw})
        return answers.pop(0) if answers else mail.Sent(True, id="re_1", status=200)

    monkeypatch.setattr(mail, "send", send)
    return sent, answers


def prefs(account, **over) -> dict:
    return {**accounts.load_prefs(account.prefs), **over}


def own_book(account) -> None:
    ledger.add_many([Transaction(date="2026-01-05", ticker="AAPL", action="buy",
                                 quantity=1, price=100.0, currency="USD")], account.db)


# ---------------------------------------------------------------- who


def test_due_from_five_to_fifteen_quiet_days_without_a_book(account):
    assert wb.due(LABEL, prefs(account), account, TODAY)
    assert not wb.due(LABEL, prefs(account, last_seen=ago(4)), account, TODAY)
    assert wb.due(LABEL, prefs(account, last_seen=ago(15)), account, TODAY)
    assert not wb.due(LABEL, prefs(account, last_seen=ago(16)), account, TODAY)


def test_whoever_left_before_the_email_existed_is_not_written_to(account):
    first = wb.SINCE
    day = first + timedelta(days=6)
    left = prefs(account, last_seen=first.isoformat())
    before = prefs(account, last_seen=(first - timedelta(days=1)).isoformat())
    assert wb.due(LABEL, left, account, day)
    assert not wb.due(LABEL, before, account, day)


@pytest.mark.parametrize("over", [
    {"email": None}, {"notify_weekly_email": False}, {"last_seen": None},
    {wb.SENT: "2026-01-01"},
])
def test_not_without_an_address_a_visit_or_the_switch_nor_twice(account, over):
    assert not wb.due(LABEL, prefs(account, **over), account, TODAY)


def test_the_sample_book_is_not_a_book(account):
    demo.seed(account.db)
    assert wb.due(LABEL, prefs(account), account, TODAY)


def test_a_book_that_imported_fine_is_the_friday_emails_reader(account):
    own_book(account)
    assert not wb.due(LABEL, prefs(account), account, TODAY)


@pytest.mark.parametrize(("import_day", "owed"), [(7, True), (5, False)])
def test_with_a_book_only_a_failure_after_the_last_import_counts(
    account, monkeypatch, import_day, owed
):
    from stocks.portfolio import last_import

    own_book(account)
    failed = datetime(2027, 2, 2, 10, tzinfo=UTC)  # six days ago
    monkeypatch.setattr(failed_files, "latest", lambda user: failed)
    record = type("R", (), {"imported_at": f"{ago(import_day)}T10:00:00+00:00"})()
    monkeypatch.setattr(last_import, "load", lambda path: record)
    assert wb.due(LABEL, prefs(account), account, TODAY) is owed


# ---------------------------------------------------------------- what


@pytest.mark.parametrize(("stored", "lang"), [
    ({"timezone": "Europe/Madrid"}, "es"), ({"timezone": "Europe/Rome"}, "it"),
    ({"timezone": "Europe/Berlin"}, "en"), ({}, "es"),
    ({"timezone": "Europe/Madrid", "language": "en"}, "en"),
])
def test_an_unpicked_language_is_read_off_the_time_zone(stored, lang):
    assert wb.lang_of(stored) == lang


@pytest.mark.parametrize("lang", ["en", "es", "it"])
@pytest.mark.parametrize("failed", [True, False])
def test_the_message_is_whole_in_every_language(lang, failed):
    email = wb.compose(LABEL, {"email": "a@example.org", "language": lang},
                       failed=failed, base_url=BASE)
    assert email is not None
    assert f"{BASE}/import_transactions" in email.text
    assert f'href="{BASE}/import_transactions"' in email.html
    assert "email." not in email.text and "email." not in email.subject
    assert len(email.text.split()) < 80


# ---------------------------------------------------------------- once


def stored(account) -> dict:
    return json.loads(account.prefs.read_text())


def test_the_tick_sends_it_once_and_never_again(account, outbox):
    sent, _ = outbox
    schedule.tick(NOW)
    assert [m["to"] for m in sent] == ["ana@example.org"]
    assert stored(account)[wb.SENT]
    for days in (0, 1, 30, 365):
        schedule.tick(NOW + timedelta(days=days))
    assert len(sent) == 1


def test_not_before_the_readers_morning(account, outbox):
    schedule.tick(NOW - timedelta(minutes=30))
    assert outbox[0] == []


def test_a_refused_send_is_tried_the_next_day_not_the_next_tick(account, outbox):
    sent, answers = outbox
    answers.append(mail.Sent(False, status=500, error="down"))
    schedule.tick(NOW)
    schedule.tick(NOW + timedelta(minutes=15))
    assert len(sent) == 1
    schedule.tick(NOW + timedelta(days=1))
    schedule.tick(NOW + timedelta(days=2))
    assert len(sent) == 2


def test_a_timeout_may_have_gone_out_so_it_is_not_repeated(account, outbox):
    sent, answers = outbox
    answers.append(mail.Sent(False, error="ReadTimeout"))
    schedule.tick(NOW)
    schedule.tick(NOW + timedelta(days=1))
    assert len(sent) == 1


def test_an_address_that_takes_no_mail_switches_the_email_off(account, outbox):
    outbox[1].append(mail.Sent(False, status=422, error="invalid"))
    schedule.tick(NOW)
    assert stored(account)["notify_weekly_email"] is False


def test_nothing_is_sent_when_the_mark_cannot_be_written(account, outbox, monkeypatch):
    def broken(*a, **k):
        raise OSError("disk")

    monkeypatch.setattr(accounts, "update_prefs", broken)
    schedule.tick(NOW)
    assert outbox[0] == []


# ---------------------------------------------------------------- failed files


def test_the_newest_kept_file_dates_the_failure(monkeypatch):
    now = datetime.now(UTC).replace(microsecond=0)
    names = [f"{(now - timedelta(days=d)).strftime('%Y%m%dT%H%M%SZ')}-{'a' * 16}.csv.enc"
             for d in (40, 6, 9)]
    monkeypatch.setattr(failed_files, "_names", lambda slug: names)
    assert failed_files.latest(LABEL) == now - timedelta(days=6)
    assert failed_files.latest("owner") is None
    monkeypatch.setattr(failed_files, "_names", lambda slug: names[:1])
    assert failed_files.latest(LABEL) is None
