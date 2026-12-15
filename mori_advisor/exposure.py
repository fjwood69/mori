"""Safe defaults when mori runs without API keys ("open mode") (v2.3.22).

Open mode means the LOADED key table is empty (``auth._KEYS`` after ``init_auth()``, which covers the legacy
``MORI_ADVISOR_API_KEY`` fallback). Every request is then accepted as "anonymous", so open mode is for one user on one
machine, and this module keeps it there:

- **Bind by mode** (:func:`bind_host`). Open mode binds loopback. A non-loopback address refuses to start unless
  ``MORI_OPEN_MODE_BIND_ANY=1`` acknowledges a container published only to the host's loopback. Keyed mode binds the
  configured host, or ``0.0.0.0``.
- **CORS is empty by default** (:func:`cors_origins`). ``*`` is honoured in keyed mode only. In open mode it's dropped
  wherever it appears in the list.
- **The request guard** (:class:`OpenModeGuard`), in open mode only:
  - ``TrustedHostMiddleware``, against DNS rebinding;
  - on every method except OPTIONS: ``Sec-Fetch-Site`` must be ``same-origin`` or ``none``; ``Origin`` must be this
    server's own origin or a listed one (a listed origin is allowed whatever ``Sec-Fetch-Site`` says); ``Origin:
    null`` and conflicting duplicate headers are refused. A request with neither header (curl, MCP clients, cron) is
    allowed.

Keyed deployments see no change here except the CORS default.
"""

from __future__ import annotations

import ipaddress
import logging
import os
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any
from urllib.parse import urlsplit

from starlette.middleware.trustedhost import TrustedHostMiddleware

logger = logging.getLogger(__name__)

BIND_ANY_ENV = "MORI_OPEN_MODE_BIND_ANY"
ALLOWED_HOSTS_ENV = "MORI_ALLOWED_HOSTS"
CORS_ENV = "MORI_CORS_ORIGINS"
LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "[::1]")
_SAME_ORIGIN_HOSTS = ("localhost", "127.0.0.1", "::1")
_ALLOWED_FETCH_SITES = ("same-origin", "none")

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]


class BindRefused(RuntimeError):
    """Open mode was asked to bind a non-loopback address without the acknowledgement. ``str()`` is the log line."""


def open_mode() -> bool:
    """True when no API keys are loaded. Reads the loaded table, never the raw environment."""
    from mori_advisor import auth

    return not auth._KEYS


def listen_port(service: str) -> int:
    """The port a service listens on: the same resolution its entry point passes to ``uvicorn.run``."""
    if service == "advisor":
        return int(os.environ.get("APP_PORT") or os.environ.get("PORT", "8968"))
    if service == "intake":
        return int(os.environ.get("MORI_INTAKE_PORT", "8971"))
    raise ValueError(f"unknown service {service!r}")


def _is_loopback(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def bind_host(env_var: str) -> str:
    """The address to bind. Call after ``init_auth()``. Raises :class:`BindRefused` in open mode on a non-loopback
    address without ``MORI_OPEN_MODE_BIND_ANY=1``."""
    raw = os.environ.get(env_var, "").strip()
    if not open_mode():
        return raw or "0.0.0.0"
    if not raw:
        _warn_open_mode("127.0.0.1")
        return "127.0.0.1"  # the acknowledgement alone never widens the bind
    if _is_loopback(raw):
        _warn_open_mode(raw)
        return raw
    if os.environ.get(BIND_ANY_ENV, "").strip() == "1":
        logger.critical(
            "OPEN MODE (no API keys) bound to %s=%s because %s=1. Every request is anonymous: this is only safe "
            "for a container published to the host's loopback. The Host and Origin checks stay on.",
            env_var,
            raw,
            BIND_ANY_ENV,
        )
        return raw
    raise BindRefused(
        f"Refusing to start: no API keys are configured (open mode) and {env_var}={raw!r} is not a loopback "
        f"address, so anyone who can reach it would be accepted. Configure API keys (MORI_API_KEYS) to serve "
        f"beyond this machine. For a container published only to the host's loopback, set {BIND_ANY_ENV}=1."
    )


def _warn_open_mode(host: str) -> None:
    """The one start-up warning for open mode (design §2.7): the bind address, the checks, and the CORS default."""
    logger.warning(
        "OPEN MODE (no API keys): every request is anonymous. Bound to %s, this machine only. Host and Origin checks "
        "are on, and CORS allows no origin unless %s lists one. Configure MORI_API_KEYS to serve other devices.",
        host,
        CORS_ENV,
    )


def cors_origins() -> list[str]:
    """``MORI_CORS_ORIGINS`` parsed. Empty by default; a ``*`` entry is dropped in open mode."""
    items = [o.strip() for o in os.environ.get(CORS_ENV, "").split(",") if o.strip()]
    if open_mode() and "*" in items:
        logger.warning(
            "%s contains '*', which open mode (no API keys) never honours: dropped", CORS_ENV
        )
        items = [o for o in items if o != "*"]
    return items


def allowed_hosts() -> list[str]:
    """The Host allowlist for open mode: loopback names plus ``MORI_ALLOWED_HOSTS``. Entries with ``*``, a port or a
    path are dropped and logged."""
    hosts = list(LOOPBACK_HOSTS)
    for raw in os.environ.get(ALLOWED_HOSTS_ENV, "").split(","):
        h = raw.strip().lower()
        if not h:
            continue
        has_port = ("]:" in h) if h.startswith("[") else (":" in h)
        if "*" in h or "/" in h or has_port:
            logger.warning(
                "%s entry %r dropped: no wildcards, ports or paths", ALLOWED_HOSTS_ENV, raw.strip()
            )
            continue
        if h not in hosts:
            hosts.append(h)
    return hosts


def _norm_origin(origin: str) -> str:
    return origin.strip().rstrip("/").lower()


def _listed(origin: str) -> bool:
    return _norm_origin(origin) in {_norm_origin(o) for o in cors_origins() if o != "*"}


def _same_origin(origin: str, port: int) -> bool:
    try:
        parts = urlsplit(origin.strip())
        origin_port = parts.port or (80 if parts.scheme.lower() == "http" else None)
    except ValueError:
        return False
    return (
        parts.scheme.lower() == "http"
        and (parts.hostname or "").lower() in _SAME_ORIGIN_HOSTS
        and origin_port == port
        and parts.path in ("", "/")
        and not parts.query
        and not parts.fragment
    )


def _header_values(scope: Scope, name: bytes) -> list[str]:
    return [v.decode("latin-1").strip() for k, v in scope.get("headers", []) if k.lower() == name]


def request_allowed(scope: Scope, port: int) -> tuple[bool, str]:
    """The open-mode Origin and Sec-Fetch-Site rules for one request. Returns (allowed, reason for the log)."""
    origins = _header_values(scope, b"origin")
    fetch_sites = [v.lower() for v in _header_values(scope, b"sec-fetch-site")]
    if len(set(origins)) > 1:
        return False, "conflicting Origin headers"
    if len(set(fetch_sites)) > 1:
        return False, "conflicting Sec-Fetch-Site headers"
    origin = origins[0] if origins else None
    fetch_site = fetch_sites[0] if fetch_sites else None
    if origin is not None:
        if origin.lower() == "null":
            return False, "Origin: null"
        if _listed(origin):
            return True, "listed origin"
        if not _same_origin(origin, port):
            return False, f"foreign Origin {origin!r}"
    if fetch_site is not None and fetch_site not in _ALLOWED_FETCH_SITES:
        return False, f"Sec-Fetch-Site: {fetch_site}"
    return True, "ok"


class OpenModeGuard:
    """Pure-ASGI guard. In keyed mode, and for lifespan scopes, it passes straight through. In open mode it applies
    the Host allowlist (``TrustedHostMiddleware``) and then :func:`request_allowed`, before any body is read."""

    def __init__(self, app: ASGIApp, service: str) -> None:
        self.app = app
        self.service = service

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket") or not open_mode():
            await self.app(scope, receive, send)
            return
        # Host names are case-insensitive. Starlette 1.10 lower-cases before matching, 1.7 doesn't: normalise here so
        # the allowlist behaves the same on every version (CI on af07e33 ran 1.10; the test venv had 1.7).
        scope = {
            **scope,
            "headers": [
                (k, v.lower()) if k.lower() == b"host" else (k, v)
                for k, v in scope.get("headers", [])
            ],
        }
        trusted = TrustedHostMiddleware(
            self._checked, allowed_hosts=allowed_hosts(), www_redirect=False
        )
        await trusted(scope, receive, send)

    async def _checked(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("method") != "OPTIONS":
            ok, reason = request_allowed(scope, listen_port(self.service))
            if not ok:
                logger.warning(
                    "open mode refused %s %s: %s",
                    scope.get("method", "WS"),
                    scope.get("path"),
                    reason,
                )
                await _forbid(scope, receive, send)
                return
        await self.app(scope, receive, send)


async def _forbid(scope: Scope, receive: Receive, send: Send) -> None:
    if scope["type"] == "websocket":
        await receive()  # websocket.connect
        await send({"type": "websocket.close", "code": 1008})
        return
    body = b"Forbidden: cross-site request refused in open mode (configure API keys to serve other origins)"
    await send(
        {
            "type": "http.response.start",
            "status": 403,
            "headers": [
                (b"content-type", b"text/plain; charset=utf-8"),
                (b"content-length", str(len(body)).encode()),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})
