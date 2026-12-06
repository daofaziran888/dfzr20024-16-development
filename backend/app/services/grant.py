"""经费项目领域服务：金额验证，关联古籍。"""
from __future__ import annotations
from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class GrantService(BaseModuleService):
    MODULE = "grant"
    ENTITY = "项目档案"
    OPERATION_TERM = "提交确认"
    ACTION_HOLD = None
    LIST_FIELDS = ["项目编号", "项目名称", "经费来源", "金额", "起止时间", "负责人", "古籍范围", "进度"]
    REQUIRED_FIELDS = ["项目名称", "经费来源", "金额"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"提交确认": "待确认", "提交项目档案": "已确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = ["撤回记录"]

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing
        amount_str = str(values.get("金额", "")).strip()
        try:
            amount = float(amount_str)
            if amount <= 0:
                return None, [f"金额 {amount_str} 必须大于0"]
            values["金额"] = amount
        except (ValueError, TypeError):
            return None, [f"金额 '{amount_str}' 不是有效数字"]
        rows = store.rows(self.MODULE)
        entry = {"id": max((int(row.get("id", 0)) for row in rows), default=0) + 1}
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        entry["status"] = self.STATUS_ORDER[0]
        entry["pending"] = True
        entry["abnormal"] = False
        rows.append(entry)
        return entry, []