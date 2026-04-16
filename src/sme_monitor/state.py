from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .models import DemandRecord


@dataclass
class MonitorState:
    seen_companies: dict[str, dict[str, Any]] = field(default_factory=dict)
    last_success_at: str | None = None
    last_total_count: int = 0
    last_error_at: str | None = None
    error_notifications: dict[str, str] = field(default_factory=dict)
    consecutive_failures: int = 0
    offline_since: str | None = None
    offline_notified_at: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "MonitorState":
        seen = data.get("seen_companies") or {}
        if isinstance(seen, list):
            seen = {str(key): {} for key in seen}
        if not isinstance(seen, dict):
            seen = {}

        error_notifications = data.get("error_notifications") or {}
        if not isinstance(error_notifications, dict):
            error_notifications = {}

        return cls(
            seen_companies={str(k): v if isinstance(v, dict) else {} for k, v in seen.items()},
            last_success_at=data.get("last_success_at"),
            last_total_count=_parse_int(data.get("last_total_count"), 0),
            last_error_at=data.get("last_error_at"),
            error_notifications={
                str(k): str(v) for k, v in error_notifications.items() if v is not None
            },
            consecutive_failures=_parse_int(data.get("consecutive_failures"), 0),
            offline_since=data.get("offline_since"),
            offline_notified_at=data.get("offline_notified_at"),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "seen_companies": self.seen_companies,
            "last_success_at": self.last_success_at,
            "last_total_count": self.last_total_count,
            "last_error_at": self.last_error_at,
            "error_notifications": self.error_notifications,
            "consecutive_failures": self.consecutive_failures,
            "offline_since": self.offline_since,
            "offline_notified_at": self.offline_notified_at,
        }

    def mark_seen(self, record: DemandRecord, seen_at: str) -> None:
        self.seen_companies[record.company_key] = {
            "enterprise_unid": record.enterprise_unid,
            "enterprise_name": record.enterprise_name,
            "first_demand_unid": record.demand_unid,
            "first_seen_at": seen_at,
        }


class StateStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def exists(self) -> bool:
        return self.path.exists()

    def load(self) -> tuple[MonitorState, bool]:
        if not self.path.exists():
            return MonitorState(), False

        with self.path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
        if not isinstance(data, dict):
            return MonitorState(), True
        return MonitorState.from_dict(data), True

    def save(self, state: MonitorState) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(
            prefix=f".{self.path.name}.",
            suffix=".tmp",
            dir=str(self.path.parent),
            text=True,
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(state.to_dict(), handle, ensure_ascii=False, indent=2, sort_keys=True)
                handle.write("\n")
            os.replace(temp_name, self.path)
        finally:
            if os.path.exists(temp_name):
                os.unlink(temp_name)


def _parse_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default
