"""The import finished later, on the machine that has the statement.

A new account often opens on a phone while the export sits in a broker's
website. The reader asks for the link, and it goes to their own address: the
one they signed in with, never one a request names.
"""

from __future__ import annotations

from datetime import UTC, datetime
from html import escape

from fastapi import APIRouter
from pydantic import BaseModel, Field

from stocks import accounts, i18n, obs
from stocks.api.deps import Writer
from stocks.api.security import Authed
from stocks.config import public_origin
from stocks.notify import mail

router = APIRouter(prefix="/import", tags=["import"])


class Reminded(BaseModel):
    sent: bool = Field(description="The email left; false when it could not.")


def available() -> bool:
    """Whether a link can be mailed at all: a sender, and an address to link."""
    return mail.configured() and bool(public_origin())


@router.post("/reminder", response_model=Reminded, summary="Email me the link")
def remind(caller: Authed, account: Writer) -> Reminded:
    """Send the signed-in reader the link to their import, once a day at most:
    the day is the idempotency key, so a second press sends nothing new."""
    base = public_origin()
    if not caller.email or not base or not mail.configured():
        return Reminded(sent=False)
    lang = str(accounts.load_prefs(account.prefs).get("language") or "en")
    url = f"{base}/import"

    def tr(key: str) -> str:
        return i18n.translate(f"import.mail_{key}", lang)

    text = f"{tr('body')}\n\n{url}\n\n{tr('why')}\n"
    html = (
        '<div style="font:16px/1.5 -apple-system,Segoe UI,sans-serif;color:#18161c">'
        f"<p>{escape(tr('body'))}</p>"
        f'<p><a href="{escape(url)}" style="display:inline-block;padding:12px 20px;'
        'border-radius:8px;background:#6a2ebf;color:#ffffff;text-decoration:none">'
        f"{escape(tr('button'))}</a></p>"
        f'<p style="font-size:13px;color:#5f5b68">{escape(tr("why"))}</p></div>'
    )
    day = datetime.now(UTC).date().isoformat()
    sent = mail.send(
        caller.email,
        tr("subject"),
        html,
        text,
        idempotency_key=f"import-reminder/{accounts.slug(caller.email)}/{day}",
        tag="import_reminder",
    )
    obs.event("import.reminder", ok=sent.ok)
    return Reminded(sent=sent.ok)
