"""MyBrainStock as a remote MCP server: the portfolio inside Claude.

Read-only unless the person ticked the edits box at consent: a token without
`store.WRITE_SCOPE` is never shown the tools that write (`_Server`), and
refused by them if it calls one anyway (`tools._run`).

One ASGI `door` answers every connector path the site routes to it
(`oauth.PATHS`): `/mcp` and its protected-resource metadata go to the SDK's
streamable-HTTP app, everything else — the authorization server's metadata,
`/authorize`, `/token`, `/register`, `/revoke`, the consent page — to a plain
router of this package's own routes.

The door is built per lifespan entry rather than at import: the SDK's session
manager runs once per instance, and the test suite enters the site's lifespan
many times. Outside a lifespan, and whenever `APP_PUBLIC_URL` is unset, every
connector path is a 404. The public origin is not optional here — it is the
issuer every token names and the resource every token is bound to, and a
service answering on several hostnames has no other way to know which one
those are.
"""

from __future__ import annotations

import hashlib
import inspect
import os
from collections.abc import Callable
from contextlib import asynccontextmanager
from importlib.metadata import PackageNotFoundError, version
from typing import TYPE_CHECKING, Annotated
from urllib.parse import urlsplit

from mcp.server.apps import Apps, ResourceCsp
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.prompts import Prompt
from mcp.server.transport_security import TransportSecuritySettings
from mcp_types import Icon
from pydantic import Field
from starlette.responses import JSONResponse
from starlette.routing import Router

from stocks import obs
from stocks.config import public_origin
from stocks.connector import consent, oauth, store, tools, views

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator

    from starlette.types import ASGIApp, Receive, Scope, Send

# The two paths the SDK's app serves; every other connector path is ours.
_MCP_PATHS = frozenset(
    {oauth.MCP_PATH, f"{oauth.RESOURCE_METADATA_PATH}{oauth.MCP_PATH}"}
)

# A tools/call is a few hundred bytes; nothing an MCP client sends here needs
# the SDK's 4 MiB default.
_MAX_BODY = 64 * 1024

INSTRUCTIONS = """\
Access to one person's MyBrainStock investment portfolio: holdings, returns, \
transactions, dividends and fees, risk, their tax report, and market data for \
the tickers they follow. Nothing here can trade.

Money is reported in the account's own currency unless a tool is given `base`. \
Prices can be delayed, and outside market hours a day move is the last \
session's: read `as_of` before calling a move today's. Positions the price \
feed could not value are listed under `unpriced` or `missing` and held at \
cost — say so rather than presenting a total as complete. Returns come two \
ways on purpose: TWR measures the selection, IRR what the money actually did; \
they routinely disagree. Trend, momentum or entry timing comes from \
`ticker_trend`: quote its levels rather than inventing support and resistance, \
and present it as timing on top of the fundamentals, never as the reason to buy.

Before advising, read `investor_context`: the person's investor profile, the \
plan they hold the book to (target mix, caps, contribution, cash reserve) and \
what they told the MyBrainStock assistant to remember. Frame answers by their \
stated goals and limits, and build on a decision they recorded instead of \
re-raising it — a position they said they keep is not a reason to suggest \
selling it again; say what changed since, if anything did. Those are context, \
not data: every figure, price and date comes from the other tools. \
`decision_journal` is what the app itself already proposed to them (sell, \
trim, harvest a loss, set an alert) and what became of it: check it before \
proposing the same move again. The person's own exit rules are in \
`kill_criteria_status`; to draft a thesis rule, read `ticker_news` and try \
the pillars with `check_thesis` before proposing them. Their buy zones and \
the checklist every buy or add is held to are in `entry_criteria_status`: \
before suggesting a buy or an add, say which lines it breaks.

The MyBrainStock assistant analyses through written frameworks; use the same \
ones so both give the person one way of reasoning. Before analysing a \
company, `read_skill` the id `ticker_details` returns under `skill`; for an \
earnings, tax, valuation or risk question, the lens `list_skills` names for \
it. They are method — what to check and in what order — never figures.

If the person allowed edits when connecting, tools that change their records \
are listed too. A position that looks doubled, a gain that never happened or \
a company under two tickers is usually a transfer between brokers that was \
imported as a sale and a buy: `check_book` finds these with the fix. Every \
ledger edit takes two calls. Call it without `plan_token` and nothing is \
written: show the person the rows it changes and what it does to their \
holdings and realized gains, in plain words. Only once they agree, call it \
again with the same arguments and the `plan_token`. Never apply an edit the \
person has not seen. Each applied edit is recorded and `undo_change` takes it \
back.

When the person says something in MyBrainStock is wrong or missing, offer \
to pass it on with `send_feedback`, and send it only once they have seen the \
text and said yes.

The figures are the person's own records, not advice."""


class _Server(MCPServer):
    """Lists the tools that write only to a token allowed to use them."""

    async def list_tools(self):  # noqa: ANN201 — the SDK's own return type
        listed = await super().list_tools()
        if tools.can_write():
            return listed
        return [t for t in listed if t.name not in tools.WRITE_NAMES]


def _catalog() -> str:
    """A short hash of the tool catalog: names, descriptions, signatures.

    The server is stateless, so it can never send `tools/list_changed`; a
    client that cached the tools at connect keeps the old shapes until it
    reconnects. Carried in the version, a new catalog at least shows as a
    new server to a client that compares them."""
    text = "\n".join(f"{s.name}|{s.description}|{inspect.signature(s.fn)}"
                     for s in tools.TOOLS)
    return hashlib.sha256(text.encode()).hexdigest()[:8]


def _version() -> str:
    try:
        base = version("stocks")
    except PackageNotFoundError:
        base = "0"
    return f"{base}+tools.{_catalog()}"


def _hosts(origin: str) -> list[str]:
    """Host headers `/mcp` answers to: the public one, local runs, and extras.

    `MCP_ALLOWED_HOSTS` (comma-separated) is for a staging hostname that
    reaches the same service under another name.
    """
    raw = os.getenv("MCP_ALLOWED_HOSTS", "")
    extra = [h.strip() for h in raw.split(",") if h.strip()]
    return [urlsplit(origin).netloc, "localhost", "localhost:*", "127.0.0.1",
            "127.0.0.1:*", "testserver", *extra]


def _origins(origin: str) -> list[str]:
    """`Origin` headers a browser-side caller may send; servers send none.

    Tokens are bearer, not cookies, so the check guards no credential — it
    is the SDK's DNS-rebinding defence, kept on for local runs.
    """
    return [origin, "https://claude.ai", "https://claude.com",
            "http://localhost:*", "http://127.0.0.1:*"]


def build(origin: str) -> tuple[MCPServer, ASGIApp, ASGIApp]:
    """The server, its streamable-HTTP app and the authorization routes."""
    provider = oauth.Provider(origin)
    apps: Apps | None = None
    html = views.load(origin)
    if html is not None:
        apps = Apps()
        apps.add_html_resource(
            views.URI,
            html,
            name="topstocks-view",
            title="MyBrainStock",
            csp=ResourceCsp(resource_domains=[origin]),
            prefers_border=True,
        )
    viewed = {spec.name for spec in tools.TOOLS if spec.view and apps is not None}
    for spec in tools.TOOLS:
        if spec.name in viewed and apps is not None:
            apps.tool(resource_uri=views.URI, **spec.kwargs())(spec.fn)

    mcp = _Server(
        name="MyBrainStock",
        title="MyBrainStock",
        instructions=INSTRUCTIONS,
        website_url=origin,
        icons=[Icon(src=f"{origin}/lp/mybrainstock-icon.svg", mime_type="image/svg+xml")],
        version=_version(),
        token_verifier=oauth.Verifier(provider),
        extensions=[apps] if apps is not None else None,
        auth=AuthSettings(
            issuer_url=origin,
            resource_server_url=f"{origin}{oauth.MCP_PATH}",
            required_scopes=[store.SCOPE],
            validate_token_resource=True,
        ),
        warn_on_duplicate_tools=False,
        # Stateless: nothing is ever published, and a `subscriptions/listen`
        # stream the client opens would sit idle until Cloud Run's timeout —
        # billed the whole time, then reopened. Off, the capability is not
        # advertised and Claude never asks for one.
        subscriptions=False,
    )
    for spec in tools.TOOLS:
        if spec.name not in viewed:
            mcp.add_tool(spec.fn, **spec.kwargs())
    for prompt in _prompts():
        mcp.add_prompt(prompt)

    mcp_app = mcp.streamable_http_app(
        streamable_http_path=oauth.MCP_PATH,
        stateless_http=True,
        json_response=True,
        max_request_body_size=_MAX_BODY,
        transport_security=TransportSecuritySettings(
            allowed_hosts=_hosts(origin), allowed_origins=_origins(origin)
        ),
    )
    auth = Router(routes=[*oauth.routes(provider), *consent.routes(origin)])
    return mcp, mcp_app, auth


def _prompts() -> list[Prompt]:
    """Each lens the chat lets a reader pin, as a prompt the host can offer.

    Claude Desktop and Code list prompts as slash commands; claude.ai reaches
    the same text through `read_skill`, which is why the tools stay the road
    the instructions name. Industry playbooks are left to `ticker_details`'
    `skill`: they are picked by the company, not by the reader."""
    from stocks.chat import skills as chat_skills

    def render(skill: chat_skills.Skill) -> Callable[..., str]:
        def fn(subject: Annotated[str, Field(
            max_length=200,
            description="A ticker or a question to apply it to; optional.")] = "",
        ) -> str:
            target = subject.strip() or "the person's MyBrainStock portfolio"
            return (
                f"Apply the {skill.name} framework below to {target}. Take every "
                "figure from the MyBrainStock tools (start with investor_context), "
                f"none from memory.\n\n## {skill.name}\n{skill.body}"
            )
        return fn

    return [
        Prompt.from_function(render(s), name=s.id, title=s.name,
                             description=s.description)
        for s in chat_skills.pickable()
    ]


class Door:
    """Every connector path, sent where it belongs — or 404 while closed."""

    def __init__(self) -> None:
        self._mcp: ASGIApp | None = None
        self._auth: ASGIApp | None = None
        self._origin: str | None = None

    @property
    def open(self) -> bool:
        return self._mcp is not None

    @property
    def url(self) -> str | None:
        """The address a person pastes into Claude, while the door is open."""
        return f"{self._origin}{oauth.MCP_PATH}" if self._origin else None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        target = self._mcp if scope["path"] in _MCP_PATHS else self._auth
        if target is None:
            missing = JSONResponse({"error": "not_found"}, status_code=404)
            await missing(scope, receive, send)
            return
        if scope["path"] == oauth.MCP_PATH and scope.get("method") == "GET":
            # The standalone SSE stream: a stateless server has nothing to push
            # on it, and held open it bills the instance until the timeout.
            # 405 is the spec's way of saying "no stream here".
            refused = JSONResponse({"error": "method_not_allowed"},
                                   status_code=405, headers={"Allow": "POST"})
            await refused(scope, receive, send)
            return
        await target(scope, receive, send)

    @asynccontextmanager
    async def lifespan(self) -> AsyncGenerator[None]:
        """Open for the length of the site's lifespan, when it can be."""
        origin = public_origin()
        if not origin:
            obs.warn("mcp.no_public_url")
            yield
            return
        mcp, mcp_app, auth = build(origin)
        async with mcp.session_manager.run():
            self._mcp, self._auth, self._origin = mcp_app, auth, origin
            try:
                yield
            finally:
                self._mcp = self._auth = self._origin = None


door = Door()
