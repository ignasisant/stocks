"""A catalog key no language has is logged as `i18n.missing`, an ERROR.

Server side from `i18n.translate`, browser side through
`POST /v1/missing-strings` (an ERROR from a signed-in reader; signed out, the
route is open, so a capped WARNING). Asking whether a key exists (`i18n.has`) logs
nothing, and a key family the app builds from data ships a label for every
member — the journal's rule chips once drew `journal.action_dividend_cut`.
"""

from __future__ import annotations

import logging

import pytest
from fastapi.testclient import TestClient

from stocks import obs
from stocks.api.app import app as fastapi_app
from stocks.chat.journal import CRITERION_RULES
from stocks.i18n import catalog, has, translate


@pytest.fixture(autouse=True)
def _fresh():
    from stocks import ratelimit

    ratelimit._events.clear()
    obs._once.clear()
    yield
    ratelimit._events.clear()
    obs._once.clear()


def _logged(caplog) -> list[logging.LogRecord]:
    return [r for r in caplog.records if getattr(r, "event", "") == "i18n.missing"]


def test_a_key_no_catalog_has_is_one_error_line(caplog):
    caplog.set_level(logging.WARNING)
    assert translate("nowhere.at_all", "es") == "nowhere.at_all"
    assert translate("nowhere.at_all", "es") == "nowhere.at_all"
    [record] = _logged(caplog)
    assert record.levelno == logging.ERROR
    assert (record.key, record.lang, record.source) == ("nowhere.at_all", "es", "server")


def test_a_key_english_has_is_not_missing(caplog):
    caplog.set_level(logging.WARNING)
    translate("common.save", "it")
    assert not has("nowhere.at_all")
    assert _logged(caplog) == []


def test_the_browser_reports_keys_once_and_the_rest_are_dropped(caplog, sign_in):
    caplog.set_level(logging.WARNING)
    client = sign_in(TestClient(fastapi_app), "reader@example.com")
    response = client.post(
        "/v1/missing-strings",
        json={
            "lang": "es",
            "keys": [
                "nowhere.at_all", "common.save", "nowhere.at_all",
                "not a key", "nodot", "x." + "y" * 200,
            ],
            "where": "review?tab=journal",
        },
    )
    assert response.status_code == 204
    [record] = _logged(caplog)
    assert record.levelno == logging.ERROR
    assert (record.key, record.lang, record.source) == ("nowhere.at_all", "es", "browser")
    assert record.where == "review?tab=journal"


def test_signed_out_keys_are_a_warning_that_never_pages(caplog):
    # The route is open: signed out, the keys are whatever the caller made up.
    caplog.set_level(logging.WARNING)
    client = TestClient(fastapi_app)
    response = client.post("/v1/missing-strings", json={"keys": ["made.up"]})
    assert response.status_code == 204
    [record] = _logged(caplog)
    assert record.levelno == logging.WARNING
    assert record.source == "browser"


def test_signed_out_keys_stop_at_an_hourly_cap_for_everyone(caplog, sign_in):
    from stocks.api.routes.client_error import MAX_NEW_KEYS_PER_HOUR

    caplog.set_level(logging.WARNING)
    client = TestClient(fastapi_app)
    sent = 0
    for batch in range(3):
        keys = [f"spam.k{batch}_{i}" for i in range(MAX_NEW_KEYS_PER_HOUR)]
        sent += len(keys)
        assert client.post("/v1/missing-strings", json={"keys": keys}).status_code == 204
    assert sent > MAX_NEW_KEYS_PER_HOUR
    assert len(_logged(caplog)) == MAX_NEW_KEYS_PER_HOUR
    events = [getattr(r, "event", "") for r in caplog.records]
    assert "i18n.missing_throttled" in events
    # A key already logged takes no slot, and a signed-in reader is never capped.
    reader = sign_in(TestClient(fastapi_app), "reader@example.com")
    reader.post("/v1/missing-strings", json={"keys": ["real.gap"]})
    assert _logged(caplog)[-1].key == "real.gap"
    assert _logged(caplog)[-1].levelno == logging.ERROR


@pytest.mark.parametrize(
    "body",
    [
        {"keys": ["a.b"], "book": 1},
        {"keys": [f"x.k{i}" for i in range(51)]},
    ],
)
def test_a_body_out_of_shape_is_refused(body):
    response = TestClient(fastapi_app).post("/v1/missing-strings", json=body)
    assert response.status_code == 422


def test_every_rule_chip_has_a_label():
    english = catalog("en")
    assert [r for r in CRITERION_RULES if f"journal.action_{r}" not in english] == []
