"""Thread-local persistent HTTP/HTTPS keep-alive connection pool (pure Python stdlib).

Reuses TCP + TLS connections across sequential PoE Trade API, poe.ninja, and Gemini REST
requests instead of opening a fresh TLS handshake on every call. Automatically retries
once if a pooled keep-alive socket was closed by the remote host.
"""

from __future__ import annotations

import http.client
import json
import ssl
import threading
import urllib.parse
from typing import Any, Iterator

_LOCAL = threading.local()
_SSL_CONTEXT = ssl.create_default_context()


class PoolHTTPError(RuntimeError):
    """HTTP error raised by the keep-alive pool with status code, headers, and body."""

    def __init__(self, status: int, reason: str, body: str, headers: dict[str, str] | None = None):
        super().__init__(f"HTTP {status} {reason}: {body[:200]}")
        self.code = status
        self.reason = reason
        self.body = body
        self.headers = headers or {}


class PoolNetworkError(RuntimeError):
    """Transport/socket error raised when the host cannot be reached."""


def _get_pool() -> dict[tuple[str, str, int], http.client.HTTPConnection]:
    pool = getattr(_LOCAL, "conns", None)
    if pool is None:
        pool = {}
        _LOCAL.conns = pool
    return pool


def _get_conn(scheme: str, host: str, port: int, timeout: float) -> http.client.HTTPConnection:
    pool = _get_pool()
    key = (scheme, host, port)
    conn = pool.get(key)
    if conn is not None:
        conn.timeout = timeout
        return conn
    if scheme == "https":
        conn = http.client.HTTPSConnection(host, port, timeout=timeout, context=_SSL_CONTEXT)
    else:
        conn = http.client.HTTPConnection(host, port, timeout=timeout)
    pool[key] = conn
    return conn


def _drop_conn(scheme: str, host: str, port: int) -> None:
    pool = _get_pool()
    conn = pool.pop((scheme, host, port), None)
    if conn is not None:
        try:
            conn.close()
        except OSError:
            pass


def close_thread_connections() -> None:
    """Close all pooled connections for the current thread."""
    pool = _get_pool()
    for conn in list(pool.values()):
        try:
            conn.close()
        except OSError:
            pass
    pool.clear()


def _parse_url(url: str) -> tuple[str, str, int, str]:
    parsed = urllib.parse.urlsplit(url)
    scheme = (parsed.scheme or "https").lower()
    host = parsed.hostname or ""
    port = parsed.port or (443 if scheme == "https" else 80)
    target = parsed.path or "/"
    if parsed.query:
        target = f"{target}?{parsed.query}"
    return scheme, host, port, target


def http_request_bytes(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
    timeout: float = 15.0,
) -> tuple[int, dict[str, str], bytes]:
    """Perform an HTTP/HTTPS request reusing thread-local keep-alive connections."""
    scheme, host, port, target = _parse_url(url)
    req_headers = {"Connection": "keep-alive"}
    if headers:
        req_headers.update(headers)

    last_exc: Exception | None = None
    for attempt in range(2):
        conn = _get_conn(scheme, host, port, timeout)
        try:
            conn.request(method, target, body=body, headers=req_headers)
            resp = conn.getresponse()
            raw = resp.read()
            resp_headers = {k: v for k, v in resp.getheaders()}
            status = resp.status
            reason = resp.reason
            if resp_headers.get("Connection", "").lower() == "close" or resp.will_close:
                _drop_conn(scheme, host, port)
            if status >= 400:
                raise PoolHTTPError(
                    status,
                    reason,
                    raw.decode("utf-8", errors="replace"),
                    resp_headers,
                )
            return status, resp_headers, raw
        except PoolHTTPError:
            raise
        except (
            http.client.RemoteDisconnected,
            http.client.CannotSendRequest,
            http.client.ResponseNotReady,
            http.client.BadStatusLine,
            BrokenPipeError,
            ConnectionResetError,
        ) as exc:
            _drop_conn(scheme, host, port)
            last_exc = exc
            if attempt == 0:
                continue
            raise PoolNetworkError(str(exc)) from exc
        except (OSError, http.client.HTTPException) as exc:
            _drop_conn(scheme, host, port)
            raise PoolNetworkError(str(exc)) from exc

    raise PoolNetworkError(str(last_exc or "Connection failed"))


def http_request_json(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    payload: dict[str, Any] | None = None,
    timeout: float = 15.0,
) -> Any:
    """Perform a JSON HTTP/HTTPS request over the persistent keep-alive pool."""
    req_headers = dict(headers or {})
    body: bytes | None = None
    if payload is not None:
        req_headers.setdefault("Content-Type", "application/json")
        body = json.dumps(payload).encode("utf-8")
    _, _, raw = http_request_bytes(
        url,
        method=method,
        headers=req_headers,
        body=body,
        timeout=timeout,
    )
    return json.loads(raw.decode("utf-8", errors="replace"))


def http_stream_sse_json(
    url: str,
    *,
    method: str = "POST",
    headers: dict[str, str] | None = None,
    payload: dict[str, Any] | None = None,
    timeout: float = 45.0,
) -> Iterator[dict[str, Any]]:
    """Stream Server-Sent Events (`data: {...}`) JSON objects incrementally over keep-alive HTTPS."""
    scheme, host, port, target = _parse_url(url)
    req_headers = {"Connection": "keep-alive", "Accept": "text/event-stream"}
    if headers:
        req_headers.update(headers)
    body: bytes | None = None
    if payload is not None:
        req_headers.setdefault("Content-Type", "application/json")
        body = json.dumps(payload).encode("utf-8")

    for attempt in range(2):
        conn = _get_conn(scheme, host, port, timeout)
        try:
            conn.request(method, target, body=body, headers=req_headers)
            resp = conn.getresponse()
            if resp.status >= 400:
                raw_err = resp.read().decode("utf-8", errors="replace")
                resp_headers = {k: v for k, v in resp.getheaders()}
                if resp.will_close:
                    _drop_conn(scheme, host, port)
                raise PoolHTTPError(resp.status, resp.reason, raw_err, resp_headers)

            # Read SSE lines incrementally
            while True:
                line_bytes = resp.readline()
                if not line_bytes:
                    break
                line = line_bytes.decode("utf-8", errors="replace").strip()
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if not data_str or data_str == "[DONE]":
                    continue
                try:
                    obj = json.loads(data_str)
                    if isinstance(obj, dict):
                        yield obj
                except json.JSONDecodeError:
                    continue

            if resp.will_close:
                _drop_conn(scheme, host, port)
            return
        except PoolHTTPError:
            raise
        except (
            http.client.RemoteDisconnected,
            http.client.CannotSendRequest,
            http.client.ResponseNotReady,
            http.client.BadStatusLine,
            BrokenPipeError,
            ConnectionResetError,
        ) as exc:
            _drop_conn(scheme, host, port)
            if attempt == 0:
                continue
            raise PoolNetworkError(str(exc)) from exc
        except (OSError, http.client.HTTPException) as exc:
            _drop_conn(scheme, host, port)
            raise PoolNetworkError(str(exc)) from exc
