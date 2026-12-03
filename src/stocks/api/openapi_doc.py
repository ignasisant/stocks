"""What the OpenAPI document says that FastAPI cannot derive (API-07).

FastAPI writes the paths, parameters and response models from the code, but
three facts a client codes against were missing from it:

* **How to authenticate.** The session cookie and the bearer token are read by
  `security.visitor` from the raw request, so no route declared a security
  scheme. Each operation now names the ones it takes, read off its own
  dependency tree rather than a list: a route that depends on `deps.writer`
  takes a session only (a token is refused on every write), a read behind
  the token gate takes either and a write behind it a session only, one that
  reads `security.caller` outside the gate (the scheduler's calls) takes the
  token, and one the gate lets a visitor through (`guest.OPEN`) takes none
  as well.
* **What an error looks like.** Every 4xx/5xx is the envelope of
  `api/errors.py`, but the document showed FastAPI's own 422 body and nothing
  else. Each operation now documents `4XX` and `5XX` with that envelope, and
  every error status a route names (422, 412…) points at it.
* **Which writes exist.** The description called the API read-only.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any

from fastapi import routing
from fastapi.dependencies.models import Dependant

from stocks import session
from stocks.api import deps, guest, security

#: The two ways in, as `components.securitySchemes`.
SCHEMES: dict[str, dict[str, Any]] = {
    "session": {
        "type": "apiKey",
        "in": "cookie",
        "name": session.COOKIE,
        "description": (
            "The cookie the app's Google sign-in sets. Reads and writes the "
            "signed-in account; `?account=` may only repeat its address."
        ),
    },
    "token": {
        "type": "http",
        "scheme": "bearer",
        "description": (
            "The deployment's API token (`[api] token`). Names nobody, so a "
            "read passes `?account=`; every write answers it 403."
        ),
    },
}

#: The body of every 4xx and 5xx (`errors.body`).
ERROR_SCHEMA: dict[str, Any] = {
    "title": "Error",
    "type": "object",
    "required": ["error", "detail"],
    "properties": {
        "error": {
            "type": "object",
            "required": ["code", "message"],
            "properties": {
                "code": {
                    "type": "string",
                    "description": (
                        "Stable slug: one per status (`not_found`, "
                        "`rate_limited`…), or a route's own where one status "
                        "means two things."
                    ),
                },
                "message": {"type": "string", "description": "For a person or a log."},
            },
        },
        "detail": {
            "description": (
                "The message again, or on a 422 the list of fields that failed. "
                "Kept for clients written before `error`."
            ),
            "anyOf": [
                {"type": "string"},
                {
                    "type": "array",
                    "items": {"$ref": "#/components/schemas/ValidationError"},
                },
            ],
        },
        "reason": {
            "type": "string",
            "description": "Why an upstream refused, when it said (`rate_limited`…).",
        },
    },
    "example": {
        "error": {"code": "not_found", "message": "unknown ticker"},
        "detail": "unknown ticker",
    },
}

_ERROR_REF = {"$ref": "#/components/schemas/Error"}
_FAMILIES = {
    "4XX": "The request was refused; `error.code` says why.",
    "5XX": (
        "The server failed; `error.code` is `internal_error`, `bad_gateway` "
        "or `unavailable`."
    ),
}


def _calls(dependant: Dependant) -> Iterator[Callable[..., Any]]:
    for sub in dependant.dependencies:
        if sub.call is not None:
            yield sub.call
        yield from _calls(sub)


def requirement(
    dependant: Dependant, path: str, methods: set[str], gate: Callable[..., Any]
) -> list[dict[str, list]] | None:
    """The security requirement of one operation, from what it depends on
    (its router's dependencies included)."""
    calls = set(_calls(dependant))
    if deps.writer in calls:
        needs = [{"session": []}]
    elif gate in calls:
        # The gate lets a token through, but every write behind it refuses one
        # (`deps.require_session`, `_admitted`, `sender`…): only a read takes it.
        reads = methods <= {"GET", "HEAD"}
        needs = [{"session": []}, {"token": []}] if reads else [{"session": []}]
    elif security.caller in calls:
        needs = [{"token": []}]
    else:
        return None
    if any((path, method) in guest.OPEN for method in methods):
        needs = [{}, *needs]
    return needs


def document(
    schema: dict[str, Any], routes: list[Any], gate: Callable[..., Any]
) -> dict[str, Any]:
    """Add the schemes, the per-operation requirements and the error envelope."""
    components = schema.setdefault("components", {})
    components.setdefault("securitySchemes", {}).update(SCHEMES)
    schemas = components.setdefault("schemas", {})
    schemas["Error"] = ERROR_SCHEMA
    # FastAPI's 422 body; the envelope replaces it, its item stays referenced.
    schemas.pop("HTTPValidationError", None)

    needs = {
        (ctx.path_format, method.lower()): requirement(
            ctx.dependant, ctx.path_format, {method}, gate
        )
        for ctx in routing.iter_route_contexts(routes)
        if isinstance(ctx.original_route, routing.APIRoute)
        and ctx.dependant is not None
        and ctx.path_format is not None
        for method in ctx.methods or ()
    }
    for path, item in schema.get("paths", {}).items():
        for method, op in item.items():
            if (req := needs.get((path, method))) is not None:
                op["security"] = req
            responses = op.setdefault("responses", {})
            for status, answer in responses.items():
                if status[0] in "45":
                    answer["content"] = {"application/json": {"schema": _ERROR_REF}}
            for family, description in _FAMILIES.items():
                responses.setdefault(family, {
                    "description": description,
                    "content": {"application/json": {"schema": _ERROR_REF}},
                })
    return schema
