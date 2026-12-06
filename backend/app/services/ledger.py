"""工序子台账的共用规则：经办权限、耗材金额校验、编号生成。

交接、领用、核销三张台账都挂在修复单/项目下，既不是独立业务模块，
也不能被其他模块随意改写已发生的事实。这里集中放置这些约束。
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable

from app.store import store

HANDOVER = "restore_handover"
REQUISITION = "material_requisition"
WRITEOFF = "material_writeoff"
RESTORE = "restore"
GRANT = "grant"

# 仍占着“当前经办人”的交接状态：同一修复单同一时刻最多一个待接手交接。
OPEN_HANDOVER_STATUSES = {"待接手", "接手确认中"}
# 中断的申请不占位，但同原经办人、同接手人重复提交时复用同一条记录。
INTERRUPTED_HANDOVER_STATUS = "交接中断"

FINANCE_ROLE = "财务"


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def next_id(rows: Iterable[dict[str, Any]]) -> int:
    return max((int(row.get("id", 0)) for row in rows), default=0) + 1


def next_no(rows: list[dict[str, Any]], field: str, prefix: str) -> str:
    """生成形如 HX-2026-001 的台账编号，按前缀内已存在的最大序号递增。"""
    year = datetime.now().strftime("%Y")
    base = f"{prefix}-{year}-"
    numbers = []
    for row in rows:
        value = str(row.get(field, ""))
        if value.startswith(base) and value[len(base):].isdigit():
            numbers.append(int(value[len(base):]))
    return f"{base}{max(numbers, default=0) + 1:03d}"


def money(value: Any, label: str) -> tuple[float | None, str | None]:
    """金额统一按 Decimal 校验，避免浮点累加把已发生的费用算歪。"""
    try:
        amount = Decimal(str(value).strip())
        if amount.is_nan() or amount.is_infinite():
            raise InvalidOperation
    except (InvalidOperation, ValueError, AttributeError):
        return None, f"{label} '{value}' 不是有效金额"
    if amount <= 0:
        return None, f"{label}必须大于0"
    return float(amount), None


def yuan(value: float | int) -> str:
    return f"{Decimal(str(value)).normalize():f}"


def entitlement(entry: dict[str, Any]) -> str:
    """修复单当前有权办理工序的经办人。

    交接生效后以当前经办人为准；未登记当前经办人时沿用修复师。
    """
    return str(entry.get("当前经办人") or entry.get("修复师") or "").strip()


def require_operator(operator: str | None, expected: str, action_label: str) -> str | None:
    operator = str(operator or "").strip()
    if not operator:
        return f"{action_label}需要经办人身份，请提供操作人"
    if expected and operator != expected:
        return f"{action_label}只能由当前经办人 {expected} 办理，{operator} 无权操作"
    return None


def require_finance(operator: str | None, role: str | None, action_label: str) -> str | None:
    operator = str(operator or "").strip()
    if not operator:
        return f"{action_label}需要财务身份，请提供操作人"
    if str(role or "").strip() != FINANCE_ROLE:
        return f"{action_label}只能由财务确认权限办理，{operator} 不是财务"
    return None


def finance_owner(entry: dict[str, Any]) -> str:
    """修复单的财务确认人；未指定时由项目负责人/财务台账默认承担。"""
    return str(entry.get("财务确认人") or "财务李").strip()


def restore_by_id(repair_id: Any) -> dict[str, Any] | None:
    try:
        target = int(repair_id)
    except (TypeError, ValueError):
        return None
    return next((r for r in store.rows(RESTORE) if int(r.get("id", 0)) == target), None)


def project_by_no(project_no: Any) -> dict[str, Any] | None:
    value = str(project_no or "").strip()
    if not value:
        return None
    for row in store.rows(GRANT):
        if str(row.get("项目编号", "")) == value or str(row.get("id", "")) == value:
            return row
    return None


def requisitions_of(repair_id: Any) -> list[dict[str, Any]]:
    try:
        target = int(repair_id)
    except (TypeError, ValueError):
        return []
    return [
        row for row in store.rows(REQUISITION)
        if int(row.get("修复单号", -1)) == target
    ]


def writeoffs_of(repair_id: Any) -> list[dict[str, Any]]:
    try:
        target = int(repair_id)
    except (TypeError, ValueError):
        return []
    return [
        row for row in store.rows(WRITEOFF)
        if int(row.get("修复单号", -1)) == target
    ]


def open_handovers_of(repair_id: Any) -> list[dict[str, Any]]:
    try:
        target = int(repair_id)
    except (TypeError, ValueError):
        return []
    return [
        row for row in store.rows(HANDOVER)
        if int(row.get("修复单号", -1)) == target
        and row.get("status") in OPEN_HANDOVER_STATUSES
    ]


def effective_handover(repair_id: Any) -> dict[str, Any] | None:
    try:
        target = int(repair_id)
    except (TypeError, ValueError):
        return None
    rows = [
        row for row in store.rows(HANDOVER)
        if int(row.get("修复单号", -1)) == target and row.get("status") == "已生效"
    ]
    return max(rows, key=lambda r: int(r.get("id", 0)), default=None)


def actual_detail(requisition: dict[str, Any]) -> list[dict[str, Any]]:
    """已实领明细：只认当初实领时留下的记录，不按后来人重算。"""
    return list(requisition.get("实领明细") or [])


def detail_key(detail: dict[str, Any]) -> tuple:
    """实领明细的唯一键：明细编号优先，缺失时退回领用单号+金额。"""
    detail_no = str(detail.get("明细编号") or "").strip()
    if detail_no:
        return ("明细编号", detail_no)
    return (
        "领用",
        str(detail.get("领用单号") or ""),
        round(float(detail.get("金额") or 0), 2),
    )
