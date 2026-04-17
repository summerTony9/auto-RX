from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Mapping

from .auth import AuthManager, AuthRefreshError
from .config import Config, ConfigError
from .models import DemandRecord

LOGGER = logging.getLogger(__name__)


class ApiError(RuntimeError):
    """Base API error."""


class AuthExpiredError(ApiError):
    """The remote service rejected the configured login state."""


class ApiResponseError(ApiError):
    """The remote service returned an unexpected response."""


RequestCallable = Callable[[str, Mapping[str, str], float], tuple[int, str]]


@dataclass(frozen=True)
class PageResult:
    records: list[DemandRecord]
    total_count: int


def default_requester(url: str, headers: Mapping[str, str], timeout: float) -> tuple[int, str]:
    request = urllib.request.Request(url, headers=dict(headers), method="GET")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        status = getattr(response, "status", response.getcode())
        charset = response.headers.get_content_charset() or "utf-8"
        body = response.read().decode(charset, errors="replace")
        return int(status), body


class ApiClient:
    def __init__(
        self,
        config: Config,
        requester: RequestCallable | None = None,
        auth_manager: AuthManager | None = None,
    ) -> None:
        self.config = config
        self.requester = requester or default_requester
        self.auth_manager = auth_manager or AuthManager(config)

    def fetch_records(self) -> tuple[list[DemandRecord], int]:
        all_records: list[DemandRecord] = []
        total_count = 0

        for page_num in range(1, self.config.max_pages + 1):
            page = self.fetch_page(page_num)
            total_count = page.total_count
            all_records.extend(page.records)

            if not page.records:
                break
            if total_count and len(all_records) >= total_count:
                break

        return all_records, total_count

    def fetch_page(self, page_num: int) -> PageResult:
        payload = self._request_json(page_num)
        result = self._extract_table_result(payload)
        rows = result.get("data")
        if rows is None:
            rows = []
        if not isinstance(rows, list):
            raise ApiResponseError("tableList.result.data is not a list")

        total_count = self._parse_int(result.get("totalCount"), default=len(rows))
        records: list[DemandRecord] = []
        for row in rows:
            if not isinstance(row, dict):
                LOGGER.warning("Skipping non-object row from API response")
                continue
            records.append(DemandRecord.from_api(row))

        return PageResult(records=records, total_count=total_count)

    def _request_json(self, page_num: int) -> dict[str, Any]:
        params = {
            "key": "100",
            "moduleName": "credit-demand",
            "viewType": "demand_view",
            "pageSize": str(self.config.page_size),
            "pageNum": str(page_num),
            "queryMap": "{}",
            "paramsMap": json.dumps(
                {"type": "2", "tabKey": "demand_hall_tab"},
                ensure_ascii=False,
                separators=(",", ":"),
            ),
        }
        url = f"{self.config.api_url}?{urllib.parse.urlencode(params)}"

        did_refresh = False
        while True:
            try:
                headers = self._headers()
            except ConfigError as exc:
                if self._refresh_authorization(exc, did_refresh):
                    did_refresh = True
                    continue
                raise AuthExpiredError(str(exc)) from exc

            try:
                return self._request_json_with_headers(url, headers)
            except AuthExpiredError as exc:
                if self._refresh_authorization(exc, did_refresh):
                    did_refresh = True
                    continue
                raise

    def _request_json_with_headers(
        self,
        url: str,
        headers: Mapping[str, str],
    ) -> dict[str, Any]:
        last_error: BaseException | None = None
        for attempt in range(1, self.config.request_retries + 1):
            try:
                status, body = self.requester(
                    url,
                    headers,
                    float(self.config.request_timeout_seconds),
                )
                return self._parse_response(status, body)
            except AuthExpiredError:
                raise
            except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError) as exc:
                last_error = exc
                if isinstance(exc, urllib.error.HTTPError):
                    if exc.code in (401, 403):
                        raise AuthExpiredError(f"HTTP {exc.code}: login state rejected") from exc
                    if 400 <= exc.code < 500:
                        raise ApiError(f"HTTP {exc.code}: request rejected") from exc

                if attempt >= self.config.request_retries:
                    break
                sleep_seconds = min(2 ** (attempt - 1), 10)
                LOGGER.warning(
                    "API request failed on attempt %s/%s; retrying in %ss: %s",
                    attempt,
                    self.config.request_retries,
                    sleep_seconds,
                    exc,
                )
                time.sleep(sleep_seconds)
            except ApiResponseError:
                raise
            except Exception as exc:  # defensive: requester may be test or custom code
                last_error = exc
                if attempt >= self.config.request_retries:
                    break
                sleep_seconds = min(2 ** (attempt - 1), 10)
                LOGGER.warning(
                    "Unexpected API request failure on attempt %s/%s; retrying in %ss: %s",
                    attempt,
                    self.config.request_retries,
                    sleep_seconds,
                    exc,
                )
                time.sleep(sleep_seconds)

        raise ApiError(f"API request failed after retries: {last_error}") from last_error

    def _headers(self) -> dict[str, str]:
        headers = {
            "Authorization": self.auth_manager.get_authorization(),
            "Cache-Control": "no-cache",
            "Accept": "application/json, text/plain, */*",
            "User-Agent": "sme-monitor/0.1",
        }
        if self.config.cookie:
            headers["Cookie"] = self.config.cookie
        return headers

    def _refresh_authorization(self, exc: BaseException, did_refresh: bool) -> bool:
        if did_refresh or not self.auth_manager.can_refresh():
            return False
        LOGGER.info("Refreshing SME authorization after login state rejection")
        try:
            self.auth_manager.refresh_authorization()
        except (AuthRefreshError, ConfigError) as refresh_exc:
            raise AuthExpiredError(
                f"{exc}; token refresh failed: {refresh_exc}"
            ) from refresh_exc
        return True

    def _parse_response(self, status: int, body: str) -> dict[str, Any]:
        if status in (401, 403):
            raise AuthExpiredError(f"HTTP {status}: login state rejected")
        if status >= 500:
            raise ApiError(f"HTTP {status}: server error")
        if status >= 400:
            raise ApiError(f"HTTP {status}: request rejected")

        try:
            payload = json.loads(body)
        except json.JSONDecodeError as exc:
            raise ApiResponseError("API response is not valid JSON") from exc

        if not isinstance(payload, dict):
            raise ApiResponseError("API response root is not an object")

        code = payload.get("code")
        message = str(payload.get("message") or "")
        if code == 200:
            return payload

        if "请先进行登录" in message or "登录" in message or code in (401, 403):
            raise AuthExpiredError(message or f"API code {code}")

        raise ApiResponseError(message or f"API code {code}")

    @staticmethod
    def _extract_table_result(payload: Mapping[str, Any]) -> dict[str, Any]:
        try:
            result = payload["data"]["tableList"]["result"]
        except (KeyError, TypeError) as exc:
            raise ApiResponseError("API response missing data.tableList.result") from exc

        if not isinstance(result, dict):
            raise ApiResponseError("data.tableList.result is not an object")
        return result

    @staticmethod
    def _parse_int(value: Any, default: int) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            return default
