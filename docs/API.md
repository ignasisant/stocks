# HTTP API conventions (`/api/v1`)

The internal API (`src/stocks/api`, mounted at `/api`, versioned in the path)
is about to meet third-party callers. This is the convention it follows, what
the audit found, and what was and was not changed. `tests/test_api_contract.py`
enforces the parts marked (T).

## Conventions

- **Path**: every route is under `/api/v1` (T). Lowercase kebab-case segments,
  `snake_case` path params (T). File-ish answers carry an extension
  (`.csv`, `.md`, `.zip`).
- **Fields and query params**: `snake_case` (T). Exception: the AG-UI chat
  protocol models, which keep the protocol's camelCase (see v2 candidates).
- **Methods**: `GET` reads and never writes; `POST` creates or runs; `PUT`
  replaces; `PATCH` edits; `DELETE` removes. Success is `200`, `201` for a
  create, `202` for accepted work, `204` for an empty answer. A `DELETE`
  answers `204` when nothing is left to say and `200` with the resulting
  state when the client would otherwise read it back (the ledger after an
  undo, the tags after one is dropped). An upsert (`POST /watchlist`) answers
  `201` when it added and `200` when it only updated.
  Two `DELETE`s take a JSON body, `{"confirm": "<the account's email>"}`:
  wiping the ledger and erasing the account. The confirmation stays out of
  the URL on purpose: a query string lands in access logs, and this one is
  an email.
- **Path params**: a security is `{symbol}` everywhere (T).
  One deliberate exception: opening a chat thread
  (`GET /chat/conversations/{id}`) or following a run (`GET /chat/runs/{rid}`)
  finishes a turn a restart cut, from its checkpoint and under the same run id
  (`routes/chat/turns._resumed`). That work was asked, and paid for, by the
  `POST` that started it; it is idempotent (a second read finds the run live,
  or the answer stored, and starts nothing) and costs no new quota.
- **Auth**: bearer token or session cookie; anything unauthenticated is `401`
  with `WWW-Authenticate: Bearer`. An anonymous caller reaches only `/me` and the
  report-only writes named in `api/guest.py`.
- **Errors** (T): every 4xx/5xx, including unknown paths, wrong methods, bad
  input and unhandled bugs, has this body (`api/errors.py`):

  ```json
  {"error": {"code": "not_found", "message": "unknown account"},
   "detail": "unknown account",
   "reason": "rate_limited"}
  ```

  `error.code` is a stable slug, one per status (`bad_request`,
  `unauthenticated`, `forbidden`, `not_found`, `method_not_allowed`,
  `conflict`, `payload_too_large`, `unsupported_media_type`,
  `validation_error`, `rate_limited`, `unavailable`, `bad_gateway`,
  `internal_error`); `error.message` is for humans. `detail` is the legacy
  spelling the web shell reads (a string, or FastAPI's list of
  `{loc, msg, type}` on a 422); `reason` appears only on upstream refusals
  (`rate_limited`, `offline`), with `Retry-After`. `detail` and `reason` stay
  until a v2. `message` may be an i18n key (`chat.rate_limited`,
  `common.storage_restore_failed`) when the shell renders it; branch on `code`
  and `reason`, never on the text. A 500 never carries the exception text.
  A route may refine `error.code` where the client branches on more than the
  status (`errors.ApiError`): a refused ledger edit answers `edit_invalid`
  (422), `edit_stale` (409, plan again), `edit_conflict` (409, the rows
  changed since the plan) or `edit_gone` (404). The per-client throttle
  answers `rate_limited` with `reason: "throttled"` and `Retry-After`. A
  request body over 32 MiB (Cloud Run's own HTTP/1 limit) is refused with
  `payload_too_large` before any route reads it.
- **Paging** (T): `limit` (bounded, per-route default) and `offset` (>= 0),
  with a `total` in the body. Helper: `api/paging.py`. No cursors, no
  `page`/`page_size`.

## Audit

203 paths (231 operations), 5 methods, 48 top-level resources, counted
from the OpenAPI document on 2026-12-01 (138 paths and 39 resources when this
audit was first written).

| Finding | Done | 
| --- | --- |
| Errors were FastAPI's `{"detail": ...}`, with a second shape (`detail` + `reason`) for upstream 503s, and framework answers (404 unknown path, 405, 422) in a third | One envelope via exception handlers on the app; `detail`/`reason` kept so `shell/api.ts` and `chat/api.ts` keep working |
| Unhandled exceptions gave Starlette's plain-text `Internal Server Error` | JSON 500 envelope, no exception text |
| `/transactions` paged with `limit`/`offset`, other lists with `limit` only, with the bounds written per route | Convention is limit/offset; `/portfolio/transactions` moved to the shared `paging.page` dependency (same names, defaults 200/1000, same schema) |
| Other lists keep `limit` alone: `/search` (20..50), `/journal` (500), `/portfolio/...` at lines with limit 50 and 200 | Left: they are top-N windows, not collections a client walks. Adding `offset` is additive, do it when a caller needs it |
| Paths and fields are already kebab / snake | Locked by test |
| camelCase fields in the AG-UI models (`threadId`, `runId`, `toolCalls`, `subagentRunId`, `mimeType`, ...) | Left: the wire format of the protocol the chat speaks, which the shell and `chat/api.ts` consume. v2 candidate |
| Mixed plural/singular roots: `/me`, `/nav`, `/progress`, `/profile`, `/prefs` (singletons) next to `/sectors`, `/connections`, `/watchlist`; `/extremes`, `/movers` as nouns without an id | Left: singletons are intentionally singular, and renaming breaks the shell and the MCP connector. v2 candidate: `/watchlist` -> `/watchlists`-style consistency is not worth a break |
| Status codes used: 200/201/202/204, 401, 403, 404, 409, 413, 415, 422 (the most used), 429, 502, 503 | Consistent enough. 401 vs 403: 401 no/invalid credentials, 403 authenticated but refused. 422 for bad input, 409 for state conflicts |
| `POST /watchlist` answered `200` where every other create answers `201`; watchlist paths named the security `{ticker}`, ticker paths `{symbol}` (API-12) | `201` on an add, `200` on the update an upsert repeat makes; `{symbol}` everywhere, same URLs. `GET /feedback/replies` stays behind `Writer`: a session-only read, like `/account/sessions` |
| `DELETE /portfolio/transactions` and `DELETE /account` take a JSON body | Kept: the confirmation is an email, and a query string would put it in access logs |
| Streaming routes (chat SSE) report failures as in-stream events once the stream has started, not as HTTP errors | Left: inherent to SSE; the envelope applies to anything refused before the first byte |
| `/chat/runs/...` public `holds` routes authenticate by run token, not account | By design, documented in `api/runs.py` |
| `/v1/journal.md`, `/portfolio/transactions.csv` return non-JSON on success | Allowed; errors on them are still the JSON envelope |
| OpenAPI is published only off Cloud Run (`STOCKS_API_DOCS=1` to override) | Left. Third-party docs need it published: decide when the API opens |

## v2 candidates (would break a client)

- Drop top-level `detail` and `reason`; keep `error.{code,message}` and move
  `reason` into `error`.
- Replace i18n keys in `message` with plain text plus a `code`.
- Snake-case the AG-UI models, or version them as their own protocol.
- Singular/plural normalisation of roots, `limit`/`offset` and `total` on
  every list.
