"""HTTP for read-only connectors. Secrets stay in request headers."""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen

from incident_investigation_agent.infrastructure.redact import redact

# One limited call waits at most this long, then tries once more.
_RATE_LIMIT_CAP_SECONDS = 2.0
_RATE_LIMIT_DEFAULT_SECONDS = 0.5


class ConnectorError(Exception):
    """A connector call failed. The message is safe to show the model."""


class RateLimited(ConnectorError):
    """The upstream asked this call to slow down. The response body is not kept."""

    def __init__(self) -> None:
        super().__init__("The source was rate limited.")


def request_json(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    payload: dict | None = None,
    timeout: float = 15,
    pause: Callable[[float], None] | None = None,
) -> object:
    data = None
    req_headers = {"Accept": "application/json", "User-Agent": "case-file"}
    if headers:
        req_headers.update(headers)
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        req_headers["Content-Type"] = "application/json"
    request = Request(url, data=data, headers=req_headers, method=method)
    raw = _read(request, timeout, req_headers, pause)
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        raise ConnectorError("The service returned a response that was not JSON.") from None


def _read(
    request: Request,
    timeout: float,
    req_headers: dict[str, str],
    pause: Callable[[float], None] | None,
) -> bytes:
    """Read the body. A rate limit waits once, up to two seconds, then tries again."""
    limited = False
    while True:
        try:
            with urlopen(request, timeout=timeout) as response:
                return response.read()
        except HTTPError as exc:
            if _is_limited(exc):
                exc.read()
                if not limited:
                    limited = True
                    (pause or time.sleep)(_wait(exc.headers))
                    continue
                raise RateLimited() from None
            detail = _redact(exc.read().decode("utf-8", errors="replace")[:300], req_headers)
            raise ConnectorError(f"HTTP {exc.code}. {detail}") from None
        except URLError as exc:
            reason = _redact(str(exc.reason), req_headers)
            raise ConnectorError(f"Could not reach the service ({reason}).") from None


def _is_limited(exc: HTTPError) -> bool:
    """429, or a GitHub 403 that still has a rate-limit header."""
    if exc.code == 429:
        return True
    if exc.code != 403 or exc.headers is None:
        return False
    remaining = str(exc.headers.get("x-ratelimit-remaining") or "")
    return remaining == "0" or exc.headers.get("retry-after") is not None


def _wait(headers) -> float:
    """Seconds to wait. A missing or huge Retry-After stays inside the cap."""
    if headers is None:
        return _RATE_LIMIT_DEFAULT_SECONDS
    raw = headers.get("retry-after")
    if raw is not None and str(raw).isdigit():
        return min(float(raw), _RATE_LIMIT_CAP_SECONDS)
    reset = headers.get("x-ratelimit-reset")
    if reset is not None and str(reset).isdigit():
        delay = int(reset) - time.time()
        if delay <= 0:
            return 0
        return min(delay, _RATE_LIMIT_CAP_SECONDS)
    return _RATE_LIMIT_DEFAULT_SECONDS


def request_json_once(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: float = 15,
    limit_bytes: int = 65536,
) -> object:
    """GET JSON. A redirect is not followed, so a bearer token stays on this host."""
    req_headers = {"Accept": "application/json", "User-Agent": "case-file"}
    if headers:
        req_headers.update(headers)
    request = Request(url, headers=req_headers, method="GET")
    opener = build_opener(_StopRedirect)
    try:
        with opener.open(request, timeout=timeout) as response:
            raw = response.read(limit_bytes)
    except ConnectorError:
        raise
    except HTTPError as exc:
        detail = _redact(exc.read().decode("utf-8", errors="replace")[:300], req_headers)
        raise ConnectorError(f"HTTP {exc.code}. {detail}") from None
    except URLError as exc:
        reason = _redact(str(exc.reason), req_headers)
        raise ConnectorError(f"Could not reach the service ({reason}).") from None
    except OSError:
        raise ConnectorError("Could not reach the service.") from None
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        raise ConnectorError("The service returned a response that was not JSON.") from None


class _StopRedirect(HTTPRedirectHandler):
    """A redirect would send the bearer token to a second host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ConnectorError("The endpoint redirected, so the call was stopped.")


def request_text(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    payload: dict | None = None,
    timeout: float = 15,
    limit_bytes: int = 65536,
) -> str:
    """POST JSON and return the body. A redirect is not followed."""
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    req_headers = {
        "Accept": "text/plain, application/json",
        "User-Agent": "case-file",
    }
    if headers:
        req_headers.update(headers)
    if data is not None:
        req_headers["Content-Type"] = "application/json"
    request = Request(url, data=data, headers=req_headers, method="POST")
    opener = build_opener(_StopRedirect)
    try:
        with opener.open(request, timeout=timeout) as response:
            raw = response.read(limit_bytes)
    except ConnectorError:
        raise
    except HTTPError as exc:
        detail = _redact(exc.read().decode("utf-8", errors="replace")[:300], req_headers)
        raise ConnectorError(f"HTTP {exc.code}. {detail}") from None
    except URLError as exc:
        reason = _redact(str(exc.reason), req_headers)
        raise ConnectorError(f"Could not reach the service ({reason}).") from None
    except OSError:
        raise ConnectorError("Could not reach the service.") from None
    return raw.decode("utf-8", errors="replace")


def _redact(text: str, headers: dict[str, str]) -> str:
    """Drop header secrets, and token shapes the header list does not name."""
    return redact(text, headers.values())
