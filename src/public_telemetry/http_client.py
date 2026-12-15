"""Resilient HTTP client with exponential backoff retries, Retry-After support, and scoped TLS allowlist."""

from __future__ import annotations

import json
import random
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class HttpResponse:
    url: str
    status: int
    headers: dict[str, str]
    content: bytes

    def text(self, default_encoding: str = "utf-8") -> str:
        ctype = self.headers.get("content-type", "")
        enc = default_encoding
        if "charset=" in ctype.lower():
            enc = ctype.lower().split("charset=", 1)[1].split(";", 1)[0].strip() or default_encoding
        try:
            return self.content.decode(enc)
        except (UnicodeDecodeError, LookupError):
            return self.content.decode("utf-8", errors="replace")

    def json(self) -> Any:
        return json.loads(self.text())


@dataclass
class TelemetryHttpClient:
    user_agent: str = "PublicTelemetryEngine/1.0"
    timeout: float = 25.0
    max_retries: int = 3
    backoff_base_sec: float = 0.25
    broken_tls_hosts: frozenset[str] = field(default_factory=frozenset)

    def _ssl_context_for(self, url: str) -> ssl.SSLContext | None:
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme != "https":
            return None
        host = (parsed.hostname or "").lower()
        if host in self.broken_tls_hosts:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            return ctx
        return ssl.create_default_context()

    def get(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        timeout: float | None = None,
    ) -> HttpResponse:
        target = url
        if params:
            sep = "&" if "?" in target else "?"
            target = f"{target}{sep}{urllib.parse.urlencode(params)}"
        req_headers = {"User-Agent": self.user_agent, "Accept": "*/*"}
        if headers:
            req_headers.update(headers)
        req_timeout = timeout if timeout is not None else self.timeout
        ctx = self._ssl_context_for(target)

        last_exc: Exception | None = None
        for attempt in range(self.max_retries + 1):
            req = urllib.request.Request(target, headers=req_headers)
            try:
                with urllib.request.urlopen(req, timeout=req_timeout, context=ctx) as resp:
                    hdrs = {k.lower(): v for k, v in resp.headers.items()}
                    return HttpResponse(url=target, status=int(resp.status), headers=hdrs, content=resp.read())
            except urllib.error.HTTPError as exc:
                last_exc = exc
                if exc.code not in {429, 500, 502, 503, 504} or attempt >= self.max_retries:
                    raise
                ra = exc.headers.get("Retry-After") if exc.headers else None
                try:
                    wait = float(ra) if ra else (self.backoff_base_sec * (2**attempt))
                except ValueError:
                    wait = self.backoff_base_sec * (2**attempt)
                time.sleep(min(10.0, wait) + random.uniform(0.0, 0.05))
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_exc = exc
                if attempt >= self.max_retries:
                    raise
                time.sleep(min(10.0, self.backoff_base_sec * (2**attempt)))

        if last_exc is not None:
            raise last_exc
        raise RuntimeError(f"Failed to fetch {target}")

    def get_json(self, url: str, *, params: dict[str, Any] | None = None, timeout: float | None = None) -> Any:
        return self.get(url, params=params, timeout=timeout).json()
