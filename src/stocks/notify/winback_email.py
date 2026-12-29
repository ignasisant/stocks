"""The win-back email — one message, once ever, to a reader who left early.

Someone signs in, does not get a portfolio in (never tried, or the statement
failed), and is not seen again. The Friday email needs a book and the dormant
nudge needs a device, so neither reaches them. This does, `AWAY_DAYS` after
the last visit, with the one step that is missing.

**Who** (`due`): an address, the email switch on, no visit for `AWAY_DAYS`
to `LATEST_DAYS`, and either no book of their own or a statement that
failed after the last one that went in. A book that imported fine is the
Friday email's reader.

**Once**: `SENT` in prefs.json, written *before* the message leaves. A crash or
a timeout in between costs the reader the email, never a second copy; only an
answer in which Resend refused it takes the mark back, for the next day.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from stocks import obs
from stocks.config import public_origin
from stocks.i18n import supported, translate
from stocks.notify import links, mail
from stocks.notify import weekly_email as base

JOB = "winback_email"
SENT = "winback_sent"
AWAY_DAYS = 5
# Gone longer than this and it is left alone: the visit is no longer fresh, and
# the accounts that left before this email existed are not written to.
LATEST_DAYS = 15
# The first last-visit day this email answers to: whoever left before it, and
# has not been back, is not written to.
SINCE = date(2026, 12, 21)

# An account whose language was never picked follows its browser, which no
# cron can ask. Its time zone is the best evidence left.
_ZONE_LANG = {
    "Europe/Madrid": "es", "Atlantic/Canary": "es", "Africa/Ceuta": "es",
    "Europe/Rome": "it", "America/Mexico_City": "es", "America/Bogota": "es",
    "America/Lima": "es", "America/Santiago": "es",
    "America/Argentina/Buenos_Aires": "es", "America/Buenos_Aires": "es",
}


def lang_of(prefs: dict) -> str:
    from stocks.notify.schedule import zone

    return supported(prefs.get("language")) or _ZONE_LANG.get(zone(prefs).key, "en")


def failed_since_import(label: str, paths) -> bool:
    """Whether the account's newest kept statement failed after its last import.

    Failed files are kept fifteen days (`failed_files.KEEP_DAYS`): an older
    failure reads as none, and the email then just says what is missing."""
    from stocks.portfolio import failed_files, last_import

    failed = failed_files.latest(label)
    if failed is None:
        return False
    record = last_import.load(paths.last_import)
    if record is None:
        return True
    try:
        done = datetime.fromisoformat(record.imported_at)
    except ValueError:
        return True
    return failed > (done if done.tzinfo else done.replace(tzinfo=UTC))


def due(label: str, prefs: dict, paths, today: date) -> bool:
    """Whether this account is owed its one email. Cheapest checks first: the
    ledger and the bucket are read only for an account quiet long enough."""
    from stocks.notify.nudge import days_away
    from stocks.portfolio import demo

    if prefs.get(SENT) or not prefs.get("email") or not prefs.get(base.PREF, True):
        return False
    away = days_away(prefs, today)
    if away is None or not AWAY_DAYS <= away <= LATEST_DAYS:
        return False
    if today - timedelta(days=away) < SINCE:
        return False
    if not demo.has_real(paths.db):
        return True
    return failed_since_import(label, paths)


def compose(label: str, prefs: dict, *, failed: bool,
            base_url: str | None = None) -> base.Email | None:
    """The message, or None without an origin its button could link to."""
    lang = lang_of(prefs)
    origin = base_url if base_url is not None else public_origin()
    url = links.page_url(links.IMPORT, origin)
    if not url:
        return None
    kind = "failed" if failed else "empty"

    def tr(key: str) -> str:
        return translate(f"email.winback_{key}", lang)

    title, body, how, cta = (
        tr(f"{kind}_title"), tr(f"{kind}_body"), tr(f"{kind}_how"), tr("cta"))
    once, stop = tr("once"), translate("email.unsubscribe", lang)
    unsubscribe = base.unsubscribe_url(label, origin)
    text = f"{title}\n\n{body}\n\n{how}\n\n{cta}: {url}\n\n{once}\n"
    if unsubscribe:
        text += f"{stop}: {unsubscribe}\n"
    return base.Email(
        subject=tr(f"{kind}_subject"), preheader=body,
        html=base.shell(lang, title, "MyBrainStock", body,
                        _card(body, how, cta, url, once, stop, unsubscribe)),
        text=text, to=str(prefs.get("email") or ""), unsubscribe=unsubscribe,
    )


def _card(body: str, how: str, cta: str, url: str, once: str, stop: str,
          unsubscribe: str | None) -> str:
    ink, muted = base.LIGHT["text"], base.LIGHT["muted"]
    foot = base.esc(once)
    if unsubscribe:
        foot += (f' · <a href="{base.esc(unsubscribe)}" class="muted" '
                 f'style="color:{muted}">{base.esc(stop)}</a>')
    return (
        f'<tr><td class="card" style="padding:24px;background:{base.LIGHT["card"]}">'
        f'<p class="text" style="margin:0 0 12px;font-size:16px;line-height:1.5;'
        f'color:{ink}">{base.esc(body)}</p>'
        f'<p class="text" style="margin:0 0 20px;font-size:16px;line-height:1.5;'
        f'color:{ink}">{base.esc(how)}</p>'
        f'<p style="margin:0 0 24px">{base.button(cta, url)}</p>'
        f'<p class="muted" style="margin:0;font-size:12px;color:{muted}">{foot}</p>'
        "</td></tr>"
    )


def send_for(label: str, paths, prefs: dict) -> str:
    """Send one account its email; the run's status."""
    from stocks import accounts

    if not mail.configured():
        return "skipped: email not configured"
    failed = False
    with obs.swallow("winback.failed_files"):
        failed = failed_since_import(label, paths)
    email = compose(label, prefs, failed=failed)
    if email is None:
        return "skipped: no public origin"
    today = datetime.now(UTC).date().isoformat()
    accounts.update_prefs(paths.prefs, {SENT: today})
    sent = mail.send(email.to, email.subject, email.html, email.text,
                     unsubscribe=email.unsubscribe,
                     idempotency_key=f"{JOB}-{label}-{today}", tag="winback")
    if sent.undeliverable:
        accounts.update_prefs(paths.prefs, {base.PREF: False})
        obs.warn("email.disabled", reason="undeliverable", status=sent.status)
    elif not sent.ok and sent.status:
        accounts.update_prefs(paths.prefs, {SENT: None})
    if sent.ok:
        return f"sent {sent.id} ({'failed' if failed else 'empty'})"
    return f"not sent: {sent.status or sent.error}"
