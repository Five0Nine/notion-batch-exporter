from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Iterable


API_VERSION = "2026-03-11"


class NotionAPIError(RuntimeError):
    """A readable Notion API failure."""

    def __init__(self, status: int, message: str, code: str | None = None):
        self.status = status
        self.code = code
        suffix = f" ({code})" if code else ""
        super().__init__(f"Notion API {status}{suffix}: {message}")


@dataclass(frozen=True)
class SearchResult:
    id: str
    title: str
    url: str
    last_edited_time: str


class NotionClient:
    """Small dependency-free client for the read-only endpoints we need."""

    def __init__(
        self,
        token: str,
        *,
        api_version: str = API_VERSION,
        timeout: float = 45.0,
        max_retries: int = 5,
        base_url: str = "https://api.notion.com/v1",
        rate_limit_per_second: float = 3.0,
    ) -> None:
        if not token.strip():
            raise ValueError("Notion token is empty")
        self.token = token.strip()
        self.api_version = api_version
        self.timeout = timeout
        self.max_retries = max_retries
        self.base_url = base_url.rstrip("/")
        self.rate_limit_per_second = rate_limit_per_second
        self._pace_lock = threading.Lock()
        self._next_request_at = 0.0

    def _wait_for_request_slot(self) -> None:
        if self.rate_limit_per_second <= 0:
            return
        interval = 1.0 / self.rate_limit_per_second
        with self._pace_lock:
            now = time.monotonic()
            scheduled = max(now, self._next_request_at)
            self._next_request_at = scheduled + interval
        delay = scheduled - now
        if delay > 0:
            time.sleep(delay)

    def _pause_requests(self, delay: float) -> None:
        with self._pace_lock:
            self._next_request_at = max(self._next_request_at, time.monotonic() + delay)

    def _request(
        self,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        query: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        url = f"{self.base_url}/{path.lstrip('/')}"
        if query:
            clean_query = {key: value for key, value in query.items() if value is not None}
            url += "?" + urllib.parse.urlencode(clean_query)
        payload = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Notion-Version": self.api_version,
            "Content-Type": "application/json",
            "User-Agent": "notion-batch-exporter/0.3",
        }

        for attempt in range(self.max_retries + 1):
            self._wait_for_request_slot()
            request = urllib.request.Request(url, data=payload, headers=headers, method=method)
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    return json.loads(response.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                raw = exc.read().decode("utf-8", errors="replace")
                try:
                    error = json.loads(raw)
                except json.JSONDecodeError:
                    error = {"message": raw or exc.reason}
                retryable = exc.code == 429 or 500 <= exc.code < 600
                if retryable and attempt < self.max_retries:
                    retry_after = exc.headers.get("Retry-After")
                    delay = float(retry_after) if retry_after else min(2**attempt, 10)
                    self._pause_requests(max(delay, 0.25))
                    continue
                raise NotionAPIError(
                    exc.code,
                    error.get("message", str(exc.reason)),
                    error.get("code"),
                ) from exc
            except urllib.error.URLError as exc:
                if attempt < self.max_retries:
                    time.sleep(min(2**attempt, 10))
                    continue
                raise RuntimeError(f"Cannot reach Notion API: {exc.reason}") from exc
        raise AssertionError("retry loop exhausted")

    def retrieve_page(self, page_id: str) -> dict[str, Any]:
        return self._request("GET", f"pages/{page_id}")

    def block_children(self, block_id: str) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        cursor: str | None = None
        while True:
            response = self._request(
                "GET",
                f"blocks/{block_id}/children",
                query={"page_size": 100, "start_cursor": cursor},
            )
            results.extend(response.get("results", []))
            if not response.get("has_more"):
                return results
            cursor = response.get("next_cursor")

    def search_pages(self, query: str = "", *, limit: int = 100) -> list[SearchResult]:
        results: list[SearchResult] = []
        cursor: str | None = None
        while len(results) < limit:
            body: dict[str, Any] = {
                "query": query,
                "page_size": min(100, limit - len(results)),
                "filter": {"property": "object", "value": "page"},
                "sort": {"direction": "descending", "timestamp": "last_edited_time"},
            }
            if cursor:
                body["start_cursor"] = cursor
            response = self._request("POST", "search", body=body)
            for page in response.get("results", []):
                results.append(
                    SearchResult(
                        id=page["id"],
                        title=page_title(page),
                        url=page.get("url", ""),
                        last_edited_time=page.get("last_edited_time", ""),
                    )
                )
            if not response.get("has_more") or not response.get("next_cursor"):
                break
            cursor = response["next_cursor"]
        return results[:limit]


def rich_text_plain(items: Iterable[dict[str, Any]]) -> str:
    return "".join(str(item.get("plain_text", "")) for item in items)


def page_title(page: dict[str, Any]) -> str:
    for prop in page.get("properties", {}).values():
        if prop.get("type") == "title":
            title = rich_text_plain(prop.get("title", [])).strip()
            if title:
                return title
    return "Untitled"
