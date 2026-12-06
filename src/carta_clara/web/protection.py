"""Protection of the public demo: limits per IP and per day, body size, headers, safe errors.

The checks per request are ASGI middlewares because FastAPI reads the whole body before
running dependencies. The daily limit wraps the LLM client, so only the letters that reach
the model count. Both counters live in memory, so the app must run with a single
worker (ADR 005).
"""

import ipaddress
import logging
import math
import os
import time
import traceback
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Lock

from fastapi import Request, Response
from pydantic import BaseModel
from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import PlainTextResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from carta_clara.ingest import DEFAULT_LIMITS
from carta_clara.llm import LLMClient, ModelTier
from carta_clara.logs import log_event

logger = logging.getLogger(__name__)

RATE_LIMIT = 10
"""Letters one IP can send per window. Every attempt counts, even if it ends in an error."""

RATE_WINDOW_SECONDS = 3600.0

DEFAULT_DAILY_LIMIT = 100
"""Letters the whole app analyzes per day, unless `DAILY_LIMIT_ENV` says otherwise."""

DAILY_LIMIT_ENV = "CARTA_CLARA_DAILY_LIMIT"
PROXY_HOPS_ENV = "CARTA_CLARA_TRUSTED_PROXY_HOPS"

MAX_BODY_BYTES = DEFAULT_LIMITS.max_bytes + 1024 * 1024
"""Largest request body: the largest PDF plus a margin for the rest of the form."""

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
        "connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), geolocation=(), microphone=()",
    "Strict-Transport-Security": "max-age=31536000",
}


@dataclass(frozen=True)
class Notice:
    """A fixed message shown instead of a result; it never includes what the user sent."""

    status: int
    title: str
    message: str
    headers: Mapping[str, str] = field(default_factory=dict)


NoticeRenderer = Callable[[Request, Notice], Response]

BODY_TOO_LARGE = Notice(
    status=413,
    title="La carta es demasiado grande",
    message=(
        f"El PDF puede ocupar como máximo {DEFAULT_LIMITS.max_bytes // (1024 * 1024)} MB. "
        "Sube solo la carta, o pega su texto."
    ),
)
UNEXPECTED_ERROR = Notice(
    status=500,
    title="No hemos podido explicar la carta",
    message="Ha ocurrido un error inesperado. Inténtalo de nuevo más tarde.",
)


def too_many_requests(retry_after: int) -> Notice:
    """The 429 notice, with the wait in minutes."""
    minutes = math.ceil(retry_after / 60)
    wait = "1 minuto" if minutes == 1 else f"{minutes} minutos"
    return Notice(
        status=429,
        title="Has enviado muchas cartas seguidas",
        message=f"Hay un máximo de cartas por hora. Podrás enviar otra dentro de {wait}.",
        headers={"Retry-After": str(retry_after)},
    )


def daily_limit_reached(retry_after: int) -> Notice:
    """The notice shown to everyone until the next day."""
    return Notice(
        status=503,
        title="Hoy no podemos explicar más cartas",
        message="La demo ha alcanzado el límite de hoy, vuelve mañana.",
        headers={"Retry-After": str(retry_after)},
    )


# --- Rate limit -----------------------------------------------------------------------------


class RateLimiter:
    """Sliding window per key, in memory. Only used from the event loop, so it has no lock."""

    def __init__(
        self,
        limit: int = RATE_LIMIT,
        window: float = RATE_WINDOW_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._limit = limit
        self._window = window
        self._clock = clock
        self._hits: dict[str, deque[float]] = {}
        self._next_purge = clock() + window

    def hit(self, key: str) -> int | None:
        """Count a request. Return `None` if allowed, or the seconds to wait if not.

        A rejected request is not counted, so retrying does not extend the wait.
        """
        now = self._clock()
        if now >= self._next_purge:
            self._purge(now)
        hits = self._hits.setdefault(key, deque())
        while hits and hits[0] <= now - self._window:
            hits.popleft()
        if len(hits) >= self._limit:
            return max(1, math.ceil(hits[0] + self._window - now))
        hits.append(now)
        return None

    def tracked_keys(self) -> int:
        """Number of keys in memory."""
        return len(self._hits)

    def _purge(self, now: float) -> None:
        """Forget the keys without recent requests, so memory (and IPs) do not pile up."""
        oldest = now - self._window
        self._hits = {key: hits for key, hits in self._hits.items() if hits[-1] > oldest}
        self._next_purge = now + self._window


class DailyLimiter:
    """Letters analyzed per UTC day by the whole app, in memory. Safe to use from threads."""

    def __init__(self, limit: int, now: Callable[[], datetime] = lambda: datetime.now(UTC)) -> None:
        self._limit = limit
        self._now = now
        self._lock = Lock()
        self._day = now().date()
        self._count = 0

    def take(self) -> bool:
        """Count one letter, or return `False` if there are none left today."""
        with self._lock:
            today = self._now().date()
            if today != self._day:
                self._day = today
                self._count = 0
            if self._count >= self._limit:
                return False
            self._count += 1
            return True

    def seconds_to_reset(self) -> int:
        """Seconds until the next UTC day."""
        now = self._now()
        tomorrow = datetime.combine(now.date() + timedelta(days=1), datetime.min.time(), UTC)
        return max(1, math.ceil((tomorrow - now).total_seconds()))


class DailyLimitReached(Exception):
    """There are no letters left today; raised instead of calling the model."""


class DailyLimitedLLM:
    """`LLMClient` for one letter that counts it for the daily limit on its first call.

    Counting there, and not when the request arrives, means that letters failing earlier
    (invalid files, bugs) do not count: otherwise anyone could close the demo for free. Once
    the model is called the letter counts, even if the call fails, because it may be billed.
    """

    def __init__(self, llm: LLMClient, limiter: DailyLimiter) -> None:
        self._llm = llm
        self._limiter = limiter
        self._counted = False

    def model_for(self, tier: ModelTier) -> str:
        return self._llm.model_for(tier)

    def structured[T: BaseModel](
        self, *, prompt: str, text: str, schema: type[T], tier: ModelTier
    ) -> T:
        if not self._counted:
            if not self._limiter.take():
                raise DailyLimitReached
            self._counted = True
        return self._llm.structured(prompt=prompt, text=text, schema=schema, tier=tier)


def _non_negative_env(name: str, default: int) -> int:
    value = int(os.environ.get(name) or default)
    if value < 0:
        raise ValueError(f"{name} must be 0 or more")
    return value


def daily_limit() -> int:
    """Letters per day for the whole app; 0 stops every analysis."""
    return _non_negative_env(DAILY_LIMIT_ENV, DEFAULT_DAILY_LIMIT)


def trusted_proxy_hops() -> int:
    """Number of proxies in front of the app (0 if it receives connections directly)."""
    return _non_negative_env(PROXY_HOPS_ENV, 0)


def client_key(scope: Scope, proxy_hops: int) -> str:
    """Key of the client for the rate limit: its IPv4 address or its IPv6 /64 network.

    Each proxy appends the address it saw to `X-Forwarded-For`, so with `n` trusted proxies
    the client is the n-th entry from the right. Entries further left are written by the
    client and cannot be trusted. Without a valid entry, the connection address is used.
    """
    if proxy_hops:
        forwarded = ",".join(Headers(scope=scope).getlist("x-forwarded-for")).split(",")
        if len(forwarded) >= proxy_hops:
            key = _network(forwarded[-proxy_hops].strip())
            if key is not None:
                return key
    host = scope["client"][0] if scope.get("client") else "unknown"
    return _network(host) or host


def _network(address: str) -> str | None:
    """Normalized IPv4 or IPv6 /64 of `address` (with or without port), or `None`."""
    if address.startswith("["):
        address = address[1:].partition("]")[0]
    elif address.count(":") == 1:
        address = address.partition(":")[0]
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is None:
            return str(ipaddress.ip_network((int(ip), 64), strict=False))
        ip = ip.ipv4_mapped
    return str(ip)


# --- Middlewares ----------------------------------------------------------------------------


class SecurityHeadersMiddleware:
    """Add the security headers to every response; only static files may be cached."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.update(SECURITY_HEADERS)
                if not scope["path"].startswith("/static/"):
                    headers["Cache-Control"] = "no-store"
            await send(message)

        await self._app(scope, receive, send_with_headers)


class SafeErrorsMiddleware:
    """Turn an unexpected exception into a fixed 500 page.

    The exception must not reach the server: uvicorn would log its message, which may quote
    the letter (a Pydantic error includes the input). Only its class and location are logged.
    """

    def __init__(self, app: ASGIApp, render: NoticeRenderer) -> None:
        self._app = app
        self._render = render

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        started = False

        async def tracked_send(message: Message) -> None:
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self._app(scope, receive, tracked_send)
            return
        except Exception as exc:
            _log_unhandled(exc)
        if not started:
            await self._error_response(scope)(scope, receive, send)

    def _error_response(self, scope: Scope) -> Response:
        """The error page, or plain text if the page itself is what fails."""
        try:
            return self._render(Request(scope), UNEXPECTED_ERROR)
        except Exception as exc:
            _log_unhandled(exc)
            return PlainTextResponse(UNEXPECTED_ERROR.message, UNEXPECTED_ERROR.status)


def _log_unhandled(exc: Exception) -> None:
    log_event(
        logger,
        "unhandled_error",
        level=logging.ERROR,
        error=type(exc).__name__,
        stack=_locations(exc),
    )


def _locations(exc: Exception, depth: int = 8) -> list[str]:
    """The innermost frames as `file:line function`: no source, no values, no message."""
    frames = list(traceback.walk_tb(exc.__traceback__))[-depth:]
    return [
        f"{Path(frame.f_code.co_filename).name}:{line} {frame.f_code.co_name}"
        for frame, line in frames
    ]


class RequestGuardMiddleware:
    """Reject a `POST` to `path` over the rate limit or the body size, before reading it.

    Only the declared size is checked here; the route's `max_body_size` counts the bytes
    actually received. The limiter and the number of proxies are in the app's state.
    """

    def __init__(self, app: ASGIApp, path: str, render: NoticeRenderer) -> None:
        self._app = app
        self._path = path
        self._render = render

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        guarded = (
            scope["type"] == "http" and scope["method"] == "POST" and scope["path"] == self._path
        )
        notice = self._check(scope) if guarded else None
        if notice is None:
            await self._app(scope, receive, send)
            return
        log_event(logger, "request_rejected", status=notice.status)
        await self._render(Request(scope), notice)(scope, receive, send)

    def _check(self, scope: Scope) -> Notice | None:
        state = scope["app"].state
        retry_after = state.rate_limiter.hit(client_key(scope, state.proxy_hops))
        if retry_after is not None:
            return too_many_requests(retry_after)
        length = Headers(scope=scope).get("content-length", "")
        if length.isdecimal() and int(length) > MAX_BODY_BYTES:
            return BODY_TOO_LARGE
        return None
