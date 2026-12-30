"""Customer support in the chat: something is wrong, missing or not found.

"No me llegan las notificaciones" is not a question about markets, and it was
answered like one: a web search, or steps the model remembered from other apps.
Three things ride on such a message instead, on every path (Gemini has no tool
loop, and a small model with one often skips it):

- the help guide's own section (`web/knowledge/support.md`, `docs`), searched
  within that guide, so a symptom told in the reader's words is matched against
  fifteen answers rather than the whole knowledge base;
- what this account actually looks like (`facts`): "your last import is from
  March" settles a figure that does not match better than five things to check;
- how to answer it (`Case.line`), ending in the way to the team.

Two things say a message is one: its own words (`wants`), at once, and the skill
router picking the `support` skill, which reads the ones no word list foresees.

And the way to the team itself: a message that asks for a person, or to report
something, gets a card with the report in the reader's own words (`asked`), and
only their Confirm sends it (`send`), to the same place as the app's feedback
button. Settled before a model is called, so it also works for a reader whose
free messages have run out.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

from stocks import obs, ratelimit
from stocks.config import DATA_DIR

if TYPE_CHECKING:
    from stocks.chat.knowledge import Passage

GUIDE = "support"  # the help guide's id in web/knowledge
KIND = "send_report"  # the proposal's kind
ASKED = "report_ask"  # the turn that asked what to tell the team
EMAIL = "soporte@mybrainstock.com"

# Sections of the guide, and passages of the other documents, on one question.
GUIDE_HITS = 2
OTHER_HITS = 2


def _fold(text: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFKD", text or "")
                   if not unicodedata.combining(ch)).lower()


# ---------------------------------------------------------------- the question

# The app or the account not doing what it should.
_SYMPTOM = re.compile(
    r"\bno (?:me |se |nos |le |ha |han |he |consigo |puedo |logro |deja |"
    r"me deja |me ha |me han |se me )*(?:funcion|carg|lleg|aparec|sal[eg]|abr|"
    r"dej|le[eoy]|cuadr|coincid|importa[rn]?\b|entr|recib|actualiz|respond|"
    r"guard|pasa nada|veo\b|encuentro)"
    r"|\bpantalla (?:en )?blanc|\ben blanco\b|\bse (?:cierra|cuelga|queda)\b"
    r"|\bcolgad|\bbloquead|\bva (?:muy |tan |super )?lent|\btarda (?:mucho|tanto|"
    r"una eternidad)|\b(?:da|dando|sale|salta) (?:un |el )?(?:error|fallo)"
    r"|\bhe encontrado (?:un |el )?(?:error|fallo|bug)|\bbug\b"
    r"|\bfalla(?:n|ndo)?\b.{0,30}\b(?:app|import|fichero|archivo|web)\b"
    r"|\besta(?:n)? (?:mal|parad|congelad|vaci)|\bvaci[ao]s?\b|\bdesapareci"
    r"|\brepetid[ao]s?\b|\bduplicad[ao]s?\b|\blleva (?:horas|dias|rato)\b"
    r"|\bque ya vendi\b|\bventa sin compra\b|\bfalta(?:n)? (?:un|una|el|la|los|"
    r"las|mi|mis) (?:dividendo|operacion|compra|venta|movimiento|accion|posicion)"
    r"|\b(?:doesn'?t|don'?t|didn'?t|does not|do not|won'?t|can'?t|cannot|not) "
    r"(?:work|load|open|arriv|receiv|get my|show up|match|import|read my|"
    r"log ?in|sign ?in|updat|sav)"
    r"|\bnot (?:working|loading|receiving|updating|matching|arriving)\b"
    r"|\b(?:is|are|keeps?|keep) (?:so |very |really )?(?:slow|broken|stuck|blank|"
    r"frozen|empty|wrong|missing|loading|crashing)\b|\bcrash|\bblank (?:page|screen)"
    r"|\bdisappeared\b|\bimport(?:ing)?\b.{0,20}\b(?:fail|error)"
    r"|\b(?:fail|error).{0,20}\bimport|\bstill (?:shows|there|appears)\b"
    r"|\bsigue (?:igual|sin|fallando|pasando|mal)|\bstill (?:not|the same|"
    r"broken|happen)|\b(?:sin|no estoy|not) (?:recibir|recibiendo|getting) "
    r"|\baviso de error|\bmensaje de error|\berror message|\b(?:site|app|web) "
    r"(?:is|esta) (?:down|caid)|\bme pone que|\bpone que tengo"
    r"|\bdoubled\b|\brepetid[ao]s?\b|\b(?:stopped|dejaron|dejado) (?:working|de )"
    r"|\bsbagliat[aoie]\b|\bnon ricevo"
    r"|\bnon (?:funziona|carica|arriva|vedo|riesco|corrisponde)|\bmy \w+ is gone\b"
    # A figure set against the broker's own.
    r"|\b(?:menor|mayor|distint\w+|diferent\w+|menos|mas)\b.{0,25}\bbroker\b"
    r"|\bbroker\b.{0,40}\b(?:distint|diferent|otra cifra|otro valor)"
    r"|\bdifferent (?:value|gain|total|price|figure)|\bdoes not match\b",
)
# The account, the service and the device it runs on.
_ACCOUNT = re.compile(
    r"\b(?:borr|elimin|cancel|cerr|dar de baja|darme de baja|unir|cambi)\w*\b"
    r".{0,25}\b(?:cuentas?|usuario|mis datos|correo|e-?mail|suscripcion)\b"
    r"|\bdar(?:me)? de baja\b|\bdos cuentas\b|\b(?:delete|close|cancel|merge|"
    r"change)\b.{0,25}\b(?:account|my data|e-?mail|subscription)\b"
    r"|\btwo accounts\b|\bunsubscri|\bsuscripcion\b|\bsubscription\b"
    r"|\bdej\w* de recibir\b|\bstop (?:the |getting |receiving )?(?:weekly )?e-?mail"
    r"|\bcontrasena\b|\bpassword\b|\biniciar sesion\b|\bcerrar (?:la )?sesion\b"
    r"|\bcierro (?:la )?sesion\b|\bentrar en (?:mi|la) (?:cuenta|app)|\blog ?in\b"
    r"|\bsign(?:ed)? (?:in|out)\b|\b(?:e-?mail|correos?) (?:de los|del|semanal)"
    r"|\bdescarg\w* (?:mis datos|la app)|\bdownload my (?:data|trades)"
    r"|\bmis datos\b|\bmy data\b|\bprivacidad\b|\bprivacy\b"
    r"|\bes (?:segur[ao]|fiable|una estafa)\b|\bis it safe\b|\bis this (?:safe|"
    r"a scam)\b|\bcuanto cuesta (?:la app|esto|mybrain|usar)|\bes gratis\b"
    r"|\bis (?:it|the app|this) (?:really )?free\b|\bhow much (?:does|is) (?:the app|"
    r"it cost|mybrain)|\bgratuit[ao]\b.{0,20}\bapp\b|\bapp\b.{0,20}\bgrati[st]"
    r"|\blimite (?:de|diario de) mensajes\b|\bme quedan mensajes\b"
    r"|\bmessage limit\b|\bout of (?:free )?messages\b|\bclave (?:de )?api\b"
    r"|\bapi key\b|\binstal\w+\b.{0,25}\b(?:app|movil|iphone|ipad|android)\b"
    r"|\b(?:app|version|aplicacion|application)\b.{0,15}\b(?:para|en|for|on)\b"
    r".{0,8}\b(?:iphone|ipad|android|movil|ios|mac|windows)\b"
    r"|\b(?:iphone|android|mobile|ios) app\b|\bapp store\b|\bgoogle play\b"
    r"|\b(?:dos|varias|otra) carteras?\b|\bcartera de mi (?:mujer|marido|pareja|"
    r"hij[oa]|padre|madre|novi[oa])|\b(?:two|several|multiple|separate) "
    r"portfolios\b|\bbrokers?\b.{0,20}\b(?:compatib|soportad|supported)"
    r"|\b(?:se puede usar|funciona) con\b|\bcada cuanto se actualiz"
    r"|\bhow often\b.{0,25}\b(?:updat|refresh)|\bcancellare\b.{0,20}\baccount\b"
    r"|\bmoney back\b|\breembols",
)
# A quote said to be wrong, or stuck. "El precio esta mal" is in _SYMPTOM.
_PRICE = re.compile(
    r"\b(?:precio|cotizacion|price|quote)\b.{0,40}\b(?:mal|incorrect\w*|"
    r"equivocad\w*|parad\w*|wrong|stale|old|antigu\w*)\b"
)


# ------------------------------------------------------------------- the team

# "El equipo directivo", "a support level" and "their support for the stock"
# are about companies, so the team is only ever somebody one writes to.
_WHO = (r"(?:(?:al|con el|a vuestro|con vuestro|vuestro|a tu|con tu) equipo"
        r"(?! (?:directivo|gestor|de (?:gestion|direccion)))"
        r"|(?:the|your|you guys'?) (?:team|developers?|devs?)(?! of\b)"
        r"|(?:al|con el|a los|con los) desarrollador(?:es)?"
        r"|(?:a|con|to|with) (?:soporte|support)"
        r"|(?:a |con )?atencion al cliente|customer (?:service|support|care)"
        r"|(?:il|al|col|con il) team\b"
        r"|(?:al |il |con il |con l')?(?:supporto|assistenza))")
_TEAM = re.compile(
    r"\b(?:avis\w+|avvis\w+|di'?|di(?:le|les|selo|llo)|deci\w+|cuent\w+|mand\w+|envi\w+|pas\w+|"
    r"report\w+|inform\w+|contact\w*|contatt\w+|habl\w+|escrib\w+|parlare|tell|"
    r"send|talk|speak|chat|notify|write|reach|let)\b(?:(?!\bequipo directivo\b)"
    r"[^.?!]){0,40}?\b" + _WHO + r"\b"
    r"|\bcontact\w* (?:\w+ ){0,2}?(?:soporte|support)\b"
    # "Alguien" and "a person" only as whom one talks to, and nobody's else:
    # "hablar con alguien de Apple" is not a request for the team.
    r"|\b(?:habl\w+|parlare|talk|speak|chat|contact\w*) (?:\w+ )??(?:con |to |with )?"
    r"(?:una persona|un human[oa]|alguien|(?:a |an )?(?:real )?(?:human|person)|"
    r"someone|una persona reale)(?: real| humana)?"
    r"(?! (?:de(?!l equipo| soporte)|del(?! equipo)|que|who|at|from|about|sobre))\b"
    r"|\b(?:reportar|report[ae]|informar de|report|flag|file)\b (?:de )?"
    r"(?:un|una|este|esto|el|a|an|this|the)?\s?(?:error|fallo|bug|problema|"
    r"problem|issue)\b"
    r"|\b(?:poner|presentar|hacer|make|file) (?:una|a)? ?(?:queja|reclamacion|"
    r"complaint)\b|\ba quien se lo (?:digo|cuento)\b|\bwho do i tell\b"
    r"|\btelefono de (?:atencion|soporte|contacto)\b|\bcorreo de (?:soporte|"
    r"contacto)\b"
)
# "Avisa al equipo de que …": what comes after it is the report.
_LEAD = re.compile(
    r"^\W*(?:(?:por favor|please|hola|hi|hello|oye)\W+)*(?:(?:puedes|podrias|"
    r"quiero|can you|could you|i want to)\s+)?"
    r"(?:avis\w+|avvis\w+|di'?|di(?:le|les)|cuent\w+|report\w+|inform\w+|tell|let|notify)\b"
    r"[^.:?!]{0,30}?\b(?:equipo|soporte|team|support|desarrollador(?:es)?|"
    r"developers?)\b(?:\s+know)?\s*(?:de que|que|che|de|that|about|:|,|-)\s*"
)
# Words a request for a person is made of: what is left says the problem.
_FILLER = frozenset("""
a al algo alguien alli an and any ayuda ayudame con contigo de del el en
encontrado error es esta este esto fallo favor found have he help hola how i in
it la le lo los me mi my necesito need no of on para persona please por puedo
que quien quiero real se si someone tell the there this to un una with would
want where can could donde como hablar talk speak report reportar bug problema
problem issue app aplicacion digo cuento y o or podria puede hay is do soporte
support equipo team contacto contactar contact escribir
""".split())
_IDEA = re.compile(r"\b(?:idea|suger\w+|suggest\w+|me gustaria que|estaria bien|"
                   r"echo en falta|anad[ai]\w*|incluy\w+|add|"
                   r"would be (?:nice|great)|feature|propuesta)\b")
_LONG = 40  # words past which nearness to the guide says little
_FOLLOW_UP_WORDS = 8  # up to this, a message may lean on the one above it
_MIN_WORDS = 3  # what a report has to say beyond the request itself


def wants(message: str) -> bool:
    """Whether the message tells a problem with the app, the account or what
    the book shows, or asks how the service works.

    By pattern first, then by how close it lands to the help guide: people tell
    a problem in words no list foresees (the patterns alone missed half of a
    set they were not written against). Wide on purpose: a false hit costs a
    page of help the answer is told to ignore."""
    if _THE_ANSWER.match(_fold(message)):
        return False
    from stocks.chat import knowledge

    return told(message) or (len(message.split()) <= _LONG
                             and knowledge.about(GUIDE, message))


# "Eso está mal": the answer above, which the drawer offers to report itself.
_THE_ANSWER = re.compile(r"^\W*(?:no\W+)?(?:eso|esto|that|this|it|questo)(?:'s| is| esta"
                         r"| e)? (?:mal|wrong|sbagliat[ao])\W*$")


def told(message: str) -> bool:
    """`wants` by its patterns alone."""
    text = _fold(message)
    return bool(_SYMPTOM.search(text) or _ACCOUNT.search(text)
                or _PRICE.search(text) or _TEAM.search(text))


def wants_team(message: str) -> bool:
    """Whether the message asks for a person, or to have the team told."""
    return bool(_TEAM.search(_fold(message)))


def _says_problem(message: str) -> bool:
    text = _TEAM.sub(" ", _fold(message))
    words = {w for w in re.findall(r"[a-z0-9]{2,}", text)} - _FILLER
    return len(words) >= _MIN_WORDS


def asked(message: str, earlier: list[dict]) -> tuple[bool, str]:
    """Whether this message is for the team, and the report it makes.

    The words are always the reader's: this message past "tell the team that",
    the whole message when it says the problem and asks for a person, or the
    last problem they told in this thread. ("", with True) when none of those
    says what is wrong: the chat then asks, and the next message is the report
    unless it is a question or a yes/no of its own."""
    before = earlier[-1] if earlier else {}
    if not wants_team(message):
        if (before.get("role") == "assistant" and before.get("action") == ASKED
                and "?" not in message and len(message.split()) >= _MIN_WORDS):
            return True, message.strip()
        return False, ""
    # Folding keeps one character per letter for the Latin text the pattern
    # reads; where it would not, the message goes whole.
    folded = _fold(message)
    lead = _LEAD.match(folded)
    if lead and len(folded) == len(message):
        rest = message[lead.end():].strip()
        if len(rest.split()) >= 2:
            return True, rest[:1].upper() + rest[1:]
    if _says_problem(message):
        return True, message.strip()
    for turn in reversed(earlier[-8:]):
        said = str(turn.get("content") or "").strip()
        if turn.get("role") == "user" and wants(said) and (
                not wants_team(said) or _says_problem(said)):
            return True, said
    return True, ""


def draft(text: str) -> dict:
    """The report's arguments, as its card holds them."""
    from stocks.web import feedback

    kind = "idea" if _IDEA.search(_fold(text)) else "bug"
    return {"text": text.strip()[:feedback.MAX_CHARS], "kind": kind}


def quoted(text: str) -> str:
    """The report as a Markdown quote, so it reads as what is being sent."""
    return "\n".join(f"> {line}".rstrip() for line in text.splitlines())


# Per account: a report and what was forgotten in it, not a loop.
REPORT_MAX = 5
REPORT_WINDOW_S = 3600
REPORT_DAY_MAX = 20
REPORT_DAY_S = 86_400


class Unsent(Exception):
    """A report that was not filed. `code` is the locale key that says why."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def send(args: dict, *, account: Path, lang: str) -> str:
    """File an approved report with the app's feedback; return the text sent.

    `account` is the account's folder, whose name is the sender the operator
    answers (`stocks feedback-reply`). Raises `Unsent`."""
    from stocks.web import feedback

    text = str(args.get("text") or "").strip()[:feedback.MAX_CHARS]
    if not text:
        raise Unsent("feedback.empty")
    hour, day = f"chat_report::{account}", f"chat_report_day::{account}"
    # The day is asked before the hour is recorded, so a refusal costs nothing.
    if (not ratelimit.remaining(day, max_events=REPORT_DAY_MAX, window_s=REPORT_DAY_S)
            or not ratelimit.allow(hour, max_events=REPORT_MAX,
                                   window_s=REPORT_WINDOW_S)):
        raise Unsent("feedback.rate_limited")
    ratelimit.allow(day, max_events=REPORT_DAY_MAX, window_s=REPORT_DAY_S)
    try:
        feedback.submit(
            text, str(args.get("kind") or "bug"), page="chat",
            sender="owner" if account == DATA_DIR else account.name, lang=lang)
    except Exception as exc:
        obs.warn("chat.report_failed", error_type=type(exc).__name__,
                 error=str(exc)[:300])
        raise Unsent("feedback.failed") from exc
    return text


# --------------------------------------------------------------- the diagnosis

_NOTIFY = re.compile(r"notific|\bavis|\bpush\b|\balert|resumen|summary|briefing|"
                     r"e-?mail|\bcorreo|viernes|friday|\bbaja\b|unsubscri|\brecib|"
                     r"\breceiv")
_LIMIT = re.compile(r"mensaje|message|limit|\bclave\b|\bkey\b|asistente|assistant|"
                    r"\bcuesta|\bcost|grati|\bfree\b|\bpag|\bpay|suscrip|subscri|"
                    r"cancel")


def _book_facts(db: Path, today: date) -> list[str]:
    from stocks import loaders
    from stocks.portfolio import demo, doctor
    from stocks.portfolio import held as held_sales
    from stocks.portfolio.fees import broker_of
    from stocks.portfolio.ledger import all_transactions

    every = all_transactions(db) if db.exists() else []
    rows = demo.without(every)
    if not rows:
        return ["No real transactions in this account"
                + (": it shows the made-up demo portfolio." if every else
                   ": nothing has been imported and confirmed yet.")]
    days = sorted(r.date[:10] for r in rows)
    out = [f"{len(rows)} transactions, first on {days[0]}, newest on {days[-1]} "
           f"({(today - date.fromisoformat(days[-1])).days} days ago)."]
    if brokers := sorted({broker_of(r) for r in rows if r.action in ("buy", "sell")}):
        out.append(f"Brokers in the portfolio: {', '.join(brokers)}.")
    waiting = len(held_sales.ready(db)) + len(held_sales.reuploads(rows, db))
    repairs = waiting + len(doctor.fixable(rows, resolve=loaders.display_symbol))
    out.append(f"Records waiting for a repair on the Import page: {repairs}."
               if repairs else "No repairable record found in the ledger.")
    if (left := len(held_sales.held(db)) - len(held_sales.ready(db))) > 0:
        out.append(f"{left} sales left out of an import because the shares they "
                   "sell are not in the portfolio.")
    return out


def _import_fact(account: Path) -> list[str]:
    from stocks.portfolio import last_import

    record = last_import.load(account / last_import.RECORD_PATH.name)
    when = last_import.imported_on(record)
    return [f"Last import still on record: {when}, {record.platform}, "
            f"{len(record.tx_ids)} rows."] if record and when else []


def _notify_facts(account: Path, prefs: dict) -> list[str]:
    from stocks.notify import schedule, webpush

    n = webpush.devices(account / "push.json")
    out = [f"Devices with notifications switched on: {n}."
           + ("" if n else " None: nothing can arrive until one is switched on "
                           "in Settings → Notifications.")]
    if not webpush.configured():
        out.append("This deployment cannot send notifications.")
    brief = schedule.slot(prefs, "briefing")
    when = "after the US close" if brief.get("close") else f"at {brief['time']}"
    out.append(f"Daily summary: {'on, ' + when if brief['on'] else 'switched off'}.")
    friday = schedule.slot(prefs, schedule.EMAIL)
    out.append(f"Friday email: {'on' if friday['on'] else 'switched off'}.")
    return out


def _limit_facts(prefs: dict) -> list[str]:
    from stocks.chat.engine import quota

    own = any(k.endswith("_key_enc") for k in prefs)
    return [f"Free assistant messages left today: {quota.free_account_left(prefs)} "
            f"of {quota.free_daily_cap(prefs)}.",
            f"Own API key saved: {'yes' if own else 'no'}."]


def facts(message: str, *, db: Path, prefs: dict,
          today: date | None = None) -> list[str]:
    """What is true of this account and bears on the message, one line each.

    Counts, dates and switches; never an amount. Each reading fails alone:
    one that cannot be read is left out, not guessed."""
    text = _fold(message)
    account = db.parent
    readings: list[Callable[[], list[str]]] = [
        lambda: _book_facts(db, today or date.today()),
        lambda: _import_fact(account),
    ]
    if _NOTIFY.search(text):
        readings.append(lambda: _notify_facts(account, prefs))
    if _LIMIT.search(text):
        readings.append(lambda: _limit_facts(prefs))
    out: list[str] = []
    for read in readings:
        try:
            out.extend(read())
        except Exception as exc:  # noqa: BLE001 — the answer goes on without it
            obs.warn("chat.support_fact_failed", error_type=type(exc).__name__,
                     error=str(exc)[:200])
    return out


# Every button and page the guide names, by the copy that draws it. The guide is
# in English only, and a model translating "Clear last import" by itself sends
# the reader looking for a button that is called something else.
LABELS = {
    "Clear last import": "import.clear_last_import",
    "Delete account": "profile.delete_title",
    "Delete all": "import.clear_all_short",
    "Download your data": "profile.export_all_title",
    "Download zip": "profile.export_all_button",
    "Email": "profile.notify_email_title",
    "Export portfolio": "profile.export_title",
    "Import": "nav.import",
    "Install as an app": "profile.install_row",
    "More": "nav.more",
    "Notifications": "profile.notifications",
    "Preferences": "profile.preferences",
    "Remove position": "ticker.remove_title",
    "Sales left out": "import.held_title",
    "Send feedback": "feedback.button",
    "Send test notification": "profile.push_test",
    "Settings": "nav.profile",
    "Share your portfolio": "circle.card_title",
    "Sign out": "profile.sessions_end",
    "Sign out everywhere else": "profile.sessions_end_others",
    "Signed-in devices": "profile.sessions_title",
    "This device": "profile.push_title",
}


def label(name: str, lang: str) -> str:
    """What `name` reads in the reader's language, without the count or the
    ellipsis some buttons end in."""
    from stocks.i18n import translate

    said = translate(LABELS[name], lang, n="")
    return re.sub(r"\s*(?:\(.*\)|…)$", "", said)


def named(passages: Sequence[Passage]) -> set[str]:
    """The buttons and pages `passages` put in bold, of those LABELS knows."""
    return {n for p in passages for bold in re.findall(r"\*\*(.+?)\*\*", p.text)
            for n in bold.split(" → ") if n in LABELS}


def shown(passages: Sequence[Passage]) -> str:
    """Those names in every language the app speaks but the guide's, for a
    search result: it does not know who reads it, and without the names a
    Spanish answer sent the reader to press "Clear last import" (prod eval
    2026-12-28). Empty when the passages name none."""
    from stocks.i18n import DEFAULT_LANG, LANGUAGES

    others = [lang for lang in LANGUAGES if lang != DEFAULT_LANG]
    names = "; ".join(
        f"{n} = " + ", ".join(f"{label(n, lang)} ({lang})" for lang in others)
        for n in sorted(named(passages)))
    return names and (
        "The app shows these buttons and pages under another name in each "
        "language. Outside English, write the name of the language you answer "
        f"in, never the English one nor a translation of your own: {names}.")


# How to ask for it, in words `asked` reads.
_ASK_FOR = {"en": "tell the team that", "es": "avisa al equipo de que",
            "it": "avvisa il team che"}


@dataclass(frozen=True)
class Case:
    facts: tuple[str, ...]
    docs: tuple[Passage, ...]

    def line(self, lang: str = "en") -> str:
        """The prompt's paragraph: this account's state, and how to help."""
        state = "\n".join(f"- {f}" for f in self.facts)
        said = named(self.docs)
        said |= {"Settings", "Notifications"} if any(
            "Settings →" in f for f in self.facts) else set()
        names = "" if lang == "en" else "; ".join(
            f"{n} = {label(n, lang)}" for n in sorted(said))
        return (
            "\n\n---\nThis may be a support question about the app or the "
            "account; if it is about investing, ignore this part. "
            + (f"The account, read just now:\n{state}\n" if state else "")
            + "Answer it like this:\n"
            "- Start with the cause the account's state shows, when it shows "
            "one, and say what you saw. When it does not, give the likeliest "
            "check first.\n"
            "- Then the steps, in order, from the documentation above: at "
            "most four, keeping the menus, file names and formats it gives, "
            "and naming only pages and buttons it names"
            + (f", by the name this reader sees ({names})" if names else "")
            + ".\n"
            "- Do not name the documents or their sections: they are cited "
            "apart.\n"
            "- Never say you fixed, sent, changed or reported anything, and "
            "promise no date.\n"
            "- When the steps may not be enough, end by saying they can ask you "
            f"here to tell the team («{_ASK_FOR.get(lang, _ASK_FOR['en'])}…») and "
            "you will draft the message for them to approve."
        )


def _another_document(message: str) -> bool:
    """Whether the ordinary search answers from somewhere other than the guide.
    The router calls "how do I import from Revolut" support too, and that one
    has a document with the exact steps."""
    from stocks.chat import knowledge

    found = knowledge.lookup(message)
    return bool(found) and found[0].doc != GUIDE


def docs(message: str) -> list[Passage]:
    """The guide's sections for the message, then what the other documents
    say about it, when they say something."""
    from stocks.chat import knowledge

    guide = knowledge.within(GUIDE, message, GUIDE_HITS)
    other = [p for p in knowledge.lookup(message) if p.doc != GUIDE]
    return [*guide, *other[:OTHER_HITS]]


def _topic(message: str, earlier: list[dict]) -> str:
    """The message, with the one above it when it only carries that one on
    ("ya lo he hecho y sigue igual" names no problem by itself)."""
    if len(message.split()) > _FOLLOW_UP_WORDS:
        return message
    above = next((str(t.get("content") or "") for t in reversed(earlier)
                  if t.get("role") == "user"), "")
    return f"{above[:300]}\n{message}" if above and wants(above) else message


def build(message: str, *, db: Path, prefs: dict, earlier: Sequence[dict] = (),
          routed: bool = False) -> Case | None:
    """The support material for the message, or None when it is not one.
    `routed` is the skill router having said it is."""
    topic = _topic(message, list(earlier))
    if not wants(message) and (
            not routed or (not wants(topic) and _another_document(topic))):
        return None
    case = Case(facts=tuple(facts(topic, db=db, prefs=prefs)),
                docs=tuple(docs(topic)))
    obs.event("chat.support", routed=routed, facts=len(case.facts),
              section=case.docs[0].section if case.docs else "-")
    return case
