from __future__ import annotations

import asyncio
import os
import time
from typing import Any

import httpx

DEFAULT_API_BASE = "https://api.riigikogu.ee"
DEFAULT_UA = (
    "parteidistsipliin-scraper/0.2 "
    "(+https://github.com/Antononlahe/riigikogulased; data CC-BY-SA 3.0)"
)


class ApiClient:
    """Polite async JSON client for api.riigikogu.ee.

    The API allows at most 1 request/second per IP (429 above that, observed live), so
    the client hard-throttles to a minimum inter-request delay and backs off on 429/5xx.
    A custom ``transport`` may be injected for tests.
    """

    def __init__(
        self,
        base_url: str | None = None,
        user_agent: str | None = None,
        delay_ms: int | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        raw_base = base_url or os.getenv("RIIGIKOGU_API_BASE") or DEFAULT_API_BASE
        self.base_url = raw_base.rstrip("/")
        self.user_agent = user_agent or os.getenv("SCRAPER_USER_AGENT") or DEFAULT_UA
        env_delay = max(1000, int(os.getenv("API_REQUEST_DELAY_MS", "1000")))
        self.delay_s = (env_delay if delay_ms is None else delay_ms) / 1000
        self._dispatch = asyncio.Lock()
        self._client = httpx.AsyncClient(
            timeout=httpx.Timeout(30.0),
            headers={"User-Agent": self.user_agent, "Accept": "application/json"},
            follow_redirects=True,
            transport=transport,
        )
        self._last_request_at: float = 0.0

    async def __aenter__(self) -> ApiClient:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self._client.aclose()

    async def get_json(self, path: str, params: dict[str, Any] | None = None) -> Any:
        resp = await self._get(self._url(path), params=params)
        return resp.json()

    async def get_bytes(self, path: str) -> bytes:
        """Fetch a binary file (e.g. a member photo). Same throttle/backoff as get_json."""
        resp = await self._get(self._url(path), accept="*/*")
        return resp.content

    def _url(self, path: str) -> str:
        return path if path.startswith("http") else f"{self.base_url}{path}"

    async def _get(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        accept: str = "application/json",
    ) -> httpx.Response:
        # Retry on transient HTTP statuses AND transport errors. A bare ConnectTimeout /
        # ReadTimeout (httpx.RequestError) used to propagate uncaught and fail the whole
        # cron run on a single slow/flaky response from the API.
        last_exc: httpx.RequestError | None = None
        for attempt in range(5):
            async with self._dispatch:
                await self._respect_delay()
            try:
                resp = await self._client.get(url, params=params, headers={"Accept": accept})
            except httpx.RequestError as exc:
                last_exc = exc
                await asyncio.sleep(2**attempt)
                continue
            if resp.status_code == 200:
                return resp
            if resp.status_code in (429, 502, 503, 504):
                await asyncio.sleep(2**attempt)
                continue
            resp.raise_for_status()
        if last_exc is not None:
            raise last_exc
        raise RuntimeError(f"failed to fetch {url} after retries")

    async def _respect_delay(self) -> None:
        elapsed = time.monotonic() - self._last_request_at
        if elapsed < self.delay_s:
            await asyncio.sleep(self.delay_s - elapsed)
        self._last_request_at = time.monotonic()
