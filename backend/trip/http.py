"""GET with retries, shared by the TomTom and Open-Meteo clients."""

from __future__ import annotations

import math
import time
from typing import Any, Callable

import requests

MAX_ATTEMPTS = 3
RETRY_BACKOFF_SECONDS = 1.0
#: Answers worth retrying: rate limit and server trouble.
RETRY_STATUSES = {429, 500, 502, 503, 504}
#: Answers handed back to the caller: success, and "bad request" whose body says why.
PASS_STATUSES = (200, 400)
#: Longest wait taken from a ``Retry-After`` header (a fixed window is at most 60 s).
MAX_RETRY_AFTER_SECONDS = 60.0
#: A header value above this is a clock time (seconds since 1970), not a number of seconds.
_CLOCK_TIME_THRESHOLD = 1_000_000_000


def _retry_after(response: Any, now: float | None = None) -> float | None:
    """Seconds a 429 asks us to wait, capped; ``None`` if no header gives a usable value.

    ``Retry-After`` is read first, then ``X-RateLimit-Reset``. A value that looks like a clock
    time (seconds since 1970) is turned into the seconds left until then.
    """
    headers = getattr(response, "headers", None) or {}
    for name in ("Retry-After", "X-RateLimit-Reset"):
        try:
            seconds = float(headers.get(name))
        except (TypeError, ValueError):
            continue
        if not math.isfinite(seconds):
            continue
        if seconds > _CLOCK_TIME_THRESHOLD:
            seconds -= time.time() if now is None else now
        if seconds > 0:
            return min(seconds, MAX_RETRY_AFTER_SECONDS)
    return None


def get_json(
    session: Any,
    url: str,
    params: dict[str, Any],
    *,
    service: str,
    error: type[Exception],
    timeout: float,
    sleep: Callable[[float], None] = time.sleep,
    rate_limit_pause: float | None = None,
) -> tuple[int, Any]:
    """GET ``url`` and return ``(status, parsed JSON)`` for a 200 or 400 answer.

    Rate limits (429), server errors (5xx) and network failures are retried up to
    ``MAX_ATTEMPTS`` times with a pause that doubles. If ``rate_limit_pause`` is given, the pause
    after a 429 is the ``Retry-After`` (or ``X-RateLimit-Reset``) header's value (capped at 60 s)
    when it has one, else that many
    seconds (for limits that reset in a fixed window). Everything else, and running out of
    attempts, raises ``error`` with a message that names ``service``. Messages never contain
    the URL, because it carries API keys.
    """
    last_problem = "no attempt was made"
    pause = 0.0
    for attempt in range(MAX_ATTEMPTS):
        if attempt:
            sleep(pause or RETRY_BACKOFF_SECONDS * 2 ** (attempt - 1))
        pause = 0.0
        try:
            response = session.get(url, params=params, timeout=timeout)
        except requests.RequestException as exc:
            last_problem = type(exc).__name__
            continue
        if response.status_code in RETRY_STATUSES:
            last_problem = f"HTTP {response.status_code}"
            if response.status_code == 429 and rate_limit_pause:
                pause = _retry_after(response) or rate_limit_pause
            continue
        if response.status_code not in PASS_STATUSES:
            raise error(f"{service} answered with HTTP {response.status_code}.")
        try:
            return response.status_code, response.json()
        except ValueError:
            raise error(f"{service} answered with something that is not JSON.") from None
    raise error(f"{service} is not responding ({last_problem}).")
