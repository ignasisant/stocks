"""A failed email or push is ERROR (it pages through the error-logs policy)
when it is ours to fix, and only a WARNING when it is the address's or the
service's weather. No alert condition of its own: each one is billed."""

from __future__ import annotations

import logging

import httpx
import pytest

from stocks.notify import mail, webpush


@pytest.fixture
def resend(monkeypatch):
    monkeypatch.setattr(mail, "_key", lambda: "k")
    monkeypatch.setattr(mail, "sender", lambda: "app@example.com")

    def answer(status: int):
        monkeypatch.setattr(
            mail.httpx,
            "post",
            lambda *a, **k: httpx.Response(
                status,
                json={"message": "no"},
                request=httpx.Request("POST", mail.API_URL),
            ),
        )

    return answer


def _level(caplog, name: str) -> int:
    (record,) = [r for r in caplog.records if r.getMessage() == name]
    return record.levelno


@pytest.mark.parametrize("status", [401, 403, 500])
def test_a_send_refused_for_our_reasons_pages(resend, caplog, status):
    resend(status)
    with caplog.at_level(logging.INFO):
        assert not mail.send("a@example.com", "s", "<p>h</p>", "t").ok
    assert _level(caplog, "email.fail") == logging.ERROR


def test_an_address_that_takes_no_mail_does_not_page(resend, caplog):
    resend(422)
    with caplog.at_level(logging.INFO):
        assert mail.send("a@example.com", "s", "<p>h</p>", "t").undeliverable
    assert _level(caplog, "email.fail") == logging.WARNING


def test_a_send_that_never_reached_resend_pages(resend, caplog, monkeypatch):
    def down(*a, **k):
        raise httpx.ConnectError("down")

    monkeypatch.setattr(mail.httpx, "post", down)
    with caplog.at_level(logging.INFO):
        assert not mail.send("a@example.com", "s", "<p>h</p>", "t").ok
    assert _level(caplog, "email.fail") == logging.ERROR


@pytest.mark.parametrize(
    ("status", "level"),
    [
        (403, logging.ERROR),  # our VAPID signature refused: every push fails
        (401, logging.ERROR),
        (400, logging.ERROR),
        (413, logging.ERROR),  # our payload too large
        (404, logging.WARNING),  # the browser dropped the subscription
        (410, logging.WARNING),
        (429, logging.WARNING),  # the push service is busy
        (503, logging.WARNING),
    ],
)
def test_a_push_refusal_pages_only_when_it_is_ours(status, level):
    assert webpush.refusal_level(status) == level
