from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable

from .client import ApiError, AuthExpiredError
from .config import Config
from .models import DemandRecord, mask_phone
from .notifier import EmailNotificationError, Notifier
from .state import MonitorState, StateStore

LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class CheckResult:
    success: bool
    baseline_created: bool = False
    total_count: int = 0
    fetched_count: int = 0
    new_count: int = 0
    error: str | None = None


class Monitor:
    def __init__(
        self,
        config: Config,
        client,
        store: StateStore,
        notifier: Notifier,
        now_func: Callable[[], str] | None = None,
    ) -> None:
        self.config = config
        self.client = client
        self.store = store
        self.notifier = notifier
        self.now_func = now_func or utc_now

    def run_forever(self) -> None:
        LOGGER.info("Starting SME monitor; interval=%ss", self.config.poll_seconds)
        while True:
            try:
                self.run_once()
            except Exception as exc:
                LOGGER.exception("Unexpected monitor failure: %s", exc)
                self._handle_error("未捕获异常", str(exc))
            time.sleep(self.config.poll_seconds)

    def run_once(self) -> CheckResult:
        try:
            records, total_count = self.client.fetch_records()
        except AuthExpiredError as exc:
            LOGGER.error("Login state expired or rejected: %s", exc)
            self._handle_error("登录态失效", str(exc))
            return CheckResult(success=False, error="auth_expired")
        except ApiError as exc:
            LOGGER.error("API request failed: %s", exc)
            self._handle_error("接口请求失败", str(exc))
            return CheckResult(success=False, error="api_error")

        state, state_exists = self.store.load()
        now = self.now_func()
        unique_records = self._unique_records(records)

        baseline_needed = not state_exists or (
            not state.last_success_at and not state.seen_companies
        )

        if baseline_needed:
            if self.config.send_baseline and unique_records:
                try:
                    self.notifier.send_new_companies(list(unique_records.values()))
                except EmailNotificationError as exc:
                    LOGGER.error("Baseline email failed; baseline was not saved: %s", exc)
                    state.last_error_at = now
                    self.store.save(state)
                    return CheckResult(success=False, error="email_error")

            for record in unique_records.values():
                state.mark_seen(record, now)
            self._notify_recovery_if_needed(state, now, len(records), total_count)
            self._mark_success(state, now, total_count)
            self.store.save(state)
            LOGGER.info(
                "Baseline created with %s companies from %s fetched records",
                len(unique_records),
                len(records),
            )
            return CheckResult(
                success=True,
                baseline_created=True,
                total_count=total_count,
                fetched_count=len(records),
                new_count=0,
            )

        new_records = [
            record
            for key, record in unique_records.items()
            if key not in state.seen_companies
        ]

        if new_records:
            try:
                self.notifier.send_new_companies(new_records)
            except EmailNotificationError as exc:
                LOGGER.error("New company email failed; new companies were not saved: %s", exc)
                state.last_error_at = now
                self.store.save(state)
                return CheckResult(success=False, error="email_error")

            for record in new_records:
                state.mark_seen(record, now)
            LOGGER.info("Detected and notified %s new companies", len(new_records))
        else:
            LOGGER.info(
                "No new companies; fetched=%s unique=%s total=%s",
                len(records),
                len(unique_records),
                total_count,
            )

        self._notify_recovery_if_needed(state, now, len(records), total_count)
        self._mark_success(state, now, total_count)
        self.store.save(state)
        return CheckResult(
            success=True,
            baseline_created=False,
            total_count=total_count,
            fetched_count=len(records),
            new_count=len(new_records),
        )

    def _unique_records(self, records: list[DemandRecord]) -> dict[str, DemandRecord]:
        unique: dict[str, DemandRecord] = {}
        for record in records:
            try:
                key = record.company_key
            except ValueError:
                LOGGER.warning(
                    "Skipping record without a usable company key; demand_unid=%s",
                    record.demand_unid or "missing",
                )
                continue

            if key not in unique:
                unique[key] = record
                LOGGER.debug(
                    "Fetched company key=%s name=%s phone=%s",
                    key,
                    record.enterprise_name or "missing",
                    mask_phone(record.contact_phone),
                )
        return unique

    def _handle_error(self, title: str, details: str) -> None:
        now = self.now_func()
        state, _ = self.store.load()
        state.last_error_at = now
        state.consecutive_failures += 1
        if not state.offline_since:
            state.offline_since = now

        threshold_reached = (
            state.consecutive_failures >= self.config.offline_failure_threshold
        )
        if threshold_reached and self._should_notify_at(state.offline_notified_at, now):
            try:
                self.notifier.send_offline(
                    title=title,
                    details=details,
                    consecutive_failures=state.consecutive_failures,
                    offline_since=state.offline_since,
                    checked_at=now,
                )
                state.offline_notified_at = now
            except EmailNotificationError as exc:
                LOGGER.error("Offline notification email failed: %s", exc)

        self.store.save(state)

    def _mark_success(self, state: MonitorState, now: str, total_count: int) -> None:
        state.last_success_at = now
        state.last_total_count = total_count
        state.last_error_at = None
        state.consecutive_failures = 0
        state.offline_since = None
        state.offline_notified_at = None

    def _notify_recovery_if_needed(
        self,
        state: MonitorState,
        now: str,
        fetched_count: int,
        total_count: int,
    ) -> None:
        if not state.offline_notified_at:
            return

        try:
            self.notifier.send_recovery(
                offline_since=state.offline_since,
                recovered_at=now,
                fetched_count=fetched_count,
                total_count=total_count,
            )
        except EmailNotificationError as exc:
            LOGGER.error("Recovery notification email failed: %s", exc)

    def _should_notify_at(self, previous: str | None, now: str) -> bool:
        if not previous:
            return True
        if self.config.error_notify_cooldown_seconds == 0:
            return True

        try:
            previous_dt = datetime.fromisoformat(previous.replace("Z", "+00:00"))
            now_dt = datetime.fromisoformat(now.replace("Z", "+00:00"))
        except ValueError:
            return True

        elapsed = (now_dt - previous_dt).total_seconds()
        return elapsed >= self.config.error_notify_cooldown_seconds


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
