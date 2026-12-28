"""Rate-limited HTTP access to NSE."""

import threading
import time

import httpx

from app.core.config import settings

ARCHIVES = "https://nsearchives.nseindia.com"
API = "https://www.nseindia.com/api"  # currently redirects to nseindia.in


class NotPublished(Exception):
    """NSE has no file at this address (weekend, holiday, or not out yet)."""


class NseClient:
    def __init__(self, min_interval: float | None = None):
        self._interval = settings.nse_min_interval_s if min_interval is None else min_interval
        self._lock = threading.Lock()
        self._next = 0.0
        self._client = httpx.Client(
            timeout=30,
            follow_redirects=True,
            headers={"User-Agent": "Mozilla/5.0", "Accept": "*/*"},
        )

    def _wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            start = max(now, self._next)
            self._next = start + self._interval
        time.sleep(max(0.0, start - now))

    def get(self, url: str, params: dict | None = None, attempts: int = 4) -> httpx.Response:
        error: Exception | None = None
        for attempt in range(attempts):
            self._wait()
            try:
                response = self._client.get(url, params=params)
            except httpx.TransportError as exc:
                error = exc
            else:
                if response.status_code == 404:
                    raise NotPublished(url)
                if response.status_code < 400:
                    return response
                error = httpx.HTTPStatusError(
                    f"{response.status_code} for {url}", request=response.request, response=response
                )
                if response.status_code not in (403, 408, 429) and response.status_code < 500:
                    raise error
            time.sleep(2 * 2**attempt)
        raise error  # type: ignore[misc]

    def json(self, path: str, params: dict | None = None):
        response = self.get(f"{API}/{path}", params=params)
        try:
            return response.json()
        except ValueError as exc:
            raise RuntimeError(f"NSE returned non-JSON for {path} (likely blocked)") from exc

    def close(self) -> None:
        self._client.close()
