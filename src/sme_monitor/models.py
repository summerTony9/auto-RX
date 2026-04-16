from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Mapping


_WHITESPACE_RE = re.compile(r"\s+")


@dataclass(frozen=True)
class DemandRecord:
    demand_unid: str = ""
    enterprise_unid: str = ""
    enterprise_name: str = ""
    contact_name: str = ""
    contact_phone: str = ""
    region: str = ""
    amount: str = ""
    term: str = ""
    guarantee: str = ""
    demand_date: str = ""
    status: str = ""
    raw: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def from_api(cls, row: Mapping[str, Any]) -> "DemandRecord":
        enterprise_info = row.get("enterpriseInfo")
        if not isinstance(enterprise_info, Mapping):
            enterprise_info = {}

        status = _clean(row.get("virtualProgressStr")) or _clean(row.get("progressStr"))
        if not status:
            status = _clean(row.get("virtualProgress")) or _clean(row.get("progress"))

        return cls(
            demand_unid=_clean(row.get("unid")),
            enterprise_unid=_clean(row.get("enterpriseUnid")) or _clean(enterprise_info.get("unid")),
            enterprise_name=_clean(row.get("enterpriseName"))
            or _clean(enterprise_info.get("enterpriseName")),
            contact_name=_clean(row.get("contactName"))
            or _clean(enterprise_info.get("contactName")),
            contact_phone=_clean(row.get("contactPhone"))
            or _clean(enterprise_info.get("contactPhone")),
            region=_clean(row.get("reserve1"))
            or _clean(row.get("regionName"))
            or _clean(enterprise_info.get("regionName")),
            amount=_clean(row.get("expFinAmt")),
            term=_clean(row.get("expFinTermStr")),
            guarantee=_clean(row.get("expGuaName")),
            demand_date=_clean(row.get("demandDate")),
            status=status,
            raw=row,
        )

    @property
    def company_key(self) -> str:
        if self.enterprise_unid:
            return f"enterprise:{self.enterprise_unid}"

        normalized_name = normalize_company_name(self.enterprise_name)
        if normalized_name:
            return f"name:{normalized_name}"

        if self.demand_unid:
            return f"demand:{self.demand_unid}"

        raise ValueError("record has no enterpriseUnid, enterpriseName, or unid")

    @property
    def company_label(self) -> str:
        return self.enterprise_name or self.enterprise_unid or self.demand_unid or "未提供"

    def display(self, value: str) -> str:
        return value if value else "未提供"


def normalize_company_name(value: str) -> str:
    value = _clean(value)
    value = _WHITESPACE_RE.sub("", value)
    return value.casefold()


def mask_phone(value: str) -> str:
    value = _clean(value)
    if len(value) < 7:
        return "***" if value else ""
    return f"{value[:3]}****{value[-4:]}"


def _clean(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()
