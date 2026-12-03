"""SEC-12: log lines name an account by a keyed pseudonym, never by the slug.

The slug's readable base is the email (`accounts.slug`), and some log lines
land in public places (the Actions logs of the notify crons). The formatters
swap `user` / `account` for `obs.pseudonym`, and the read side (`stocks
logs`) folds old raw-slug lines onto the same name.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import logging

import pytest

from stocks import logs_query as lq
from stocks import obs
from stocks.accounts import slug

SLUG = "jane_doe_example_com_ab12cd34"


@pytest.fixture
def keyed(monkeypatch):
    monkeypatch.setenv("AUTH_COOKIE_SECRET", "test-cookie-secret")
    obs._keys.clear()
    yield "test-cookie-secret"
    obs._keys.clear()


def _record(**fields) -> logging.LogRecord:
    rec = logging.LogRecord("stocks", logging.INFO, __file__, 1, "x.event", None, None)
    for name, value in fields.items():
        setattr(rec, name, value)
    return rec


def test_pseudonym_is_the_keyed_hmac_of_the_slug(keyed):
    key = hmac.new(keyed.encode(), b"stocks.obs.user/v1", hashlib.sha256).digest()
    want = "u_" + hmac.new(key, SLUG.encode(), hashlib.sha256).hexdigest()[:12]
    assert obs.pseudonym(SLUG) == want


def test_pseudonym_is_idempotent_and_keeps_the_stand_ins(keyed):
    name = obs.pseudonym(SLUG)
    assert obs.pseudonym(name) == name
    for stand_in in ("", "-", "anon", "guest", "owner", None):
        assert obs.pseudonym(stand_in) == (stand_in or "")


def test_an_email_names_the_same_account_as_its_slug(keyed):
    email = "Jane.Doe@Example.com"
    assert obs.pseudonym(email) == obs.pseudonym(slug(email))
    assert "jane" not in obs.pseudonym(email)


def test_without_the_secret_names_are_still_hidden(monkeypatch):
    monkeypatch.delenv("AUTH_COOKIE_SECRET", raising=False)
    monkeypatch.setattr("stocks.secrets_env.section", lambda _name: {})
    name = obs.pseudonym(SLUG)
    assert name.startswith("u_") and "jane" not in name


@pytest.mark.parametrize("formatter", [obs.CloudLoggingFormatter, obs.PlainFormatter])
def test_formatters_never_write_the_slug(keyed, formatter, monkeypatch):
    monkeypatch.setattr(obs, "_ctx", type(obs._ctx)("t", default=None))
    obs.bind(user=SLUG)
    out = formatter().format(_record(account=SLUG, n=1))
    assert "jane" not in out
    assert out.count(obs.pseudonym(SLUG)) >= 1
    if formatter is obs.CloudLoggingFormatter:
        line = json.loads(out)
        assert line["user"] == line["account"] == obs.pseudonym(SLUG)


def test_logs_query_merges_an_old_raw_line_with_a_new_one(keyed):
    def launch(user, at):
        return {"timestamp": at, "severity": "INFO",
                "jsonPayload": {"event": "app.launch", "user": user, "device": "iphone"}}

    rows = lq.installs([launch(SLUG, "2026-12-01T10:00:00Z"),
                        launch(obs.pseudonym(SLUG), "2026-12-03T10:00:00Z")])["rows"]
    (row,) = rows
    assert row["user"] == obs.pseudonym(SLUG)
    assert row["launches"] == 2


def test_the_user_filter_finds_both_spellings(keyed):
    f = lq.build_filter(user=SLUG)
    assert f'jsonPayload.user="{SLUG}"' in f
    assert f'jsonPayload.user="{obs.pseudonym(SLUG)}"' in f


def test_alerts_fanout_prints_pseudonyms(keyed, monkeypatch, capsys):
    from stocks import cli
    from stocks.notify import fanout

    monkeypatch.setattr(fanout, "run_alerts_fanout", lambda: {SLUG: "2 sent"})
    cli.cmd_alerts(argparse.Namespace(all_users=True))
    out = capsys.readouterr().out
    assert "jane" not in out
    assert f"{obs.pseudonym(SLUG)}: 2 sent" in out


def test_a_pseudonym_resolves_back_to_its_account(keyed, monkeypatch):
    from stocks import cli
    from stocks.notify import fanout

    monkeypatch.setattr(fanout, "_slugs", lambda: ["other_ffffffff", SLUG])
    assert cli._account_named(obs.pseudonym(SLUG)) == SLUG
    assert cli._account_named(SLUG) == SLUG
    with pytest.raises(SystemExit):
        cli._account_named("u_000000000000")
