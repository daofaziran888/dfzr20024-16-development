"""材料领用领域服务：申请、审批、实领确认与余量查询。

实际领用一经登记就是事实：明细里的金额、经办人和时间都不能被后手改写。
交接只改变“剩余待领由谁确认”，不改变已经实领的部分。
"""
from __future__ import annotations

from typing import Any

from app.services import ledger
from app.services.base import BaseModuleService
from app.store import store


class MaterialRequisitionService(BaseModuleService):
    MODULE = ledger.REQUISITION
    ENTITY = "材料领用单"
    OPERATION_TERM = "实领确认"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "领用单号", "项目编号", "项目名称", "修复单号", "经办人", "材料名称",
        "申请金额", "实领金额", "待领金额", "待领确认人", "待领确认状态",
    ]
    REQUIRED_FIELDS = ["修复单号", "经办人", "材料名称", "申请金额"]
    STATUS_ORDER = ["草稿", "待审批", "待实领", "部分实领", "已实领", "已撤回"]
    ACTION_RULES = {
        "提交申请": "待审批",
        "审批通过": "待实领",
        "实领确认": None,
        "待领确认": None,
        "撤回记录": "已撤回",
    }
    NEGATIVE_ACTIONS = ["撤回记录"]

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        with store.edit_many(ledger.REQUISITION, ledger.RESTORE, ledger.GRANT):
            return self._create_entry(values)

    def run_action(
        self,
        entry_id: int,
        action: str,
        *,
        operator: str | None = None,
        role: str | None = None,
        amount: float | str | None = None,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        # 实领确认会同时更新修复单的物料摘要，放进同一事务避免半截状态。
        with store.edit_many(ledger.REQUISITION, ledger.RESTORE):
            return self._run_action(
                entry_id, action, operator=operator, role=role, amount=amount, values=values)

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing

        repair = ledger.restore_by_id(values.get("修复单号"))
        if repair is None:
            return None, [f"修复单号 {values.get('修复单号')} 不存在或已归档"]
        if repair.get("status") not in ("已确认",):
            return None, [f"修复单 {repair['id']} 状态为 {repair.get('status')}，不能办理材料领用"]

        project_no = str(values.get("项目编号") or repair.get("项目编号") or "").strip()
        if project_no:
            project = ledger.project_by_no(project_no)
            if project is None:
                return None, [f"项目编号 {project_no} 在经费项目中未找到"]
            repair_project = str(repair.get("项目编号") or "").strip()
            if repair_project and project_no != repair_project:
                return None, [
                    f"修复单 {repair['id']} 属于项目 {repair_project}，不能记到项目 {project_no}"
                ]

        requested, error = ledger.money(values.get("申请金额"), "申请金额")
        if error:
            return None, [error]

        operator = str(values.get("经办人")).strip()
        current = ledger.entitlement(repair)
        if current and operator != current:
            return None, [
                f"修复单 {repair['id']} 当前经办人是 {current}，材料领用只能由当前经办人办理；"
                f"{operator} 需先完成工序交接"
            ]

        rows = store.rows(self.MODULE)
        entry = {
            "id": ledger.next_id(rows),
            "领用单号": str(values.get("领用单号") or ledger.next_no(rows, "领用单号", "LY")),
            "项目编号": project_no,
            "项目名称": (ledger.project_by_no(project_no) or {}).get("项目名称", "")
            if project_no else "",
            "修复单号": repair["id"],
            "经办人": str(values.get("经办人")).strip(),
            "材料名称": str(values.get("材料名称")).strip(),
            "申请金额": requested,
            "实领金额": 0.0,
            "待领金额": requested,
            "待领确认人": "",
            "待领确认状态": "未审批",
            "待领安排": "",
            "实领明细": [],
            "申请说明": str(values.get("申请说明") or "").strip(),
            "登记时间": ledger.now_text(),
            "status": "草稿",
            "pending": True,
            "abnormal": False,
        }
        rows.append(entry)
        return entry, []

    def _run_action(
        self,
        entry_id: int,
        action: str,
        *,
        operator: str | None = None,
        role: str | None = None,
        amount: float | str | None = None,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        values = values or {}
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action not in self.ACTION_RULES:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
        operator_text = str(operator or "").strip()

        if action == "提交申请":
            if entry.get("status") not in ("草稿", "待审批", "待实领"):
                return None, f"领用单 {entry_id} 当前状态为 {entry.get('status')}，不能提交"
            error = ledger.require_operator(operator, entry.get("经办人", ""), "提交申请")
            if error:
                return None, error
            entry["status"] = "待审批"
            entry["pending"] = True
            entry["待领确认状态"] = "待审批"
            return entry, f"领用申请已提交，待审批；申请金额 {ledger.yuan(float(entry['申请金额']))} 元"

        if action == "审批通过":
            if entry.get("status") != "待审批":
                return None, f"领用单 {entry_id} 当前状态为 {entry.get('status')}，不能审批"
            project = ledger.project_by_no(entry.get("项目编号"))
            owner = str((project or {}).get("负责人") or "").strip()
            if not operator_text:
                return None, "审批通过需要审批人身份，请提供操作人"
            if owner and operator_text != owner:
                return None, f"审批通过只能由项目负责人 {owner} 办理，{operator_text} 无权审批"
            entry["status"] = "待实领"
            entry["pending"] = True
            entry["审批人"] = operator_text
            entry["审批时间"] = ledger.now_text()
            entry["待领确认状态"] = "待实领"
            entry["待领确认人"] = entry.get("待领确认人") or entry.get("经办人", "")
            return entry, f"领用申请已审批通过，待实领 {ledger.yuan(float(entry['申请金额']))} 元"

        if action in ("实领确认", "待领确认"):
            if role:
                values.setdefault("操作角色", role)
            return self._confirm_actual(entry, operator_text, amount, values)

        if action == "撤回记录":
            if entry.get("实领明细"):
                return None, "领用单已有实领明细，已登记的实际领用事实不能撤回"
            if entry.get("status") in ("已实领", "已撤回"):
                return None, f"领用单 {entry_id} 当前状态为 {entry.get('status')}，不能撤回"
            error = ledger.require_operator(operator, entry.get("经办人", ""), "撤回领用单")
            if error:
                return None, error
            entry["status"] = "已撤回"
            entry["pending"] = False
            entry["abnormal"] = True
            return entry, f"领用单 {entry_id} 已撤回，尚未实领的申请金额不进入核销"
        return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

    def _confirm_actual(
        self,
        entry: dict[str, Any],
        operator: str,
        amount: float | str | None,
        values: dict[str, Any],
    ) -> tuple[dict[str, Any] | None, str]:
        pending_amount = float(entry.get("待领金额") or 0)
        if pending_amount <= 0:
            return None, f"领用单 {entry['id']} 已没有待领金额，不能重复实领"
        expected = str(entry.get("待领确认人") or entry.get("经办人") or "").strip()
        if not operator:
            return None, "实领确认需要经办人身份，请提供操作人"
        caller_role = str(values.get("操作角色") or "").strip()
        is_finance = caller_role == ledger.FINANCE_ROLE
        if is_finance:
            # 财务只能按已实际发生的明细回查/受理，不能替经办人补登记实领。
            return None, (
                f"实领确认只能由经办人 {expected or entry.get('经办人')} 办理，"
                "财务不能改动已登记的实领事实"
            )
        if expected and operator != expected:
            return None, (
                f"剩余待领只能由 {expected} 确认实际领用，{operator} 无权改动已登记事实"
            )
        if not expected and operator != entry.get("经办人"):
            return None, f"实领确认只能由领用经办人 {entry.get('经办人')} 办理"

        if amount is None:
            amount = values.get("实领金额", pending_amount)
        confirmed, error = ledger.money(amount, "实领金额")
        if error:
            return None, [error][0]
        if confirmed > pending_amount + 1e-9:
            return None, (
                f"实领金额 {ledger.yuan(confirmed)} 元超过待领金额 "
                f"{ledger.yuan(pending_amount)} 元，未实领部分不能算作已确认"
            )

        details = list(entry.get("实领明细") or [])
        serial = len(details) + 1
        detail_no = f"{entry.get('领用单号')}-{serial:02d}"
        source = "首次实领" if not details else "后续实领"
        details.append({
            "明细编号": detail_no,
            "领用单号": entry.get("领用单号"),
            "材料名称": entry.get("材料名称"),
            "金额": confirmed,
            "经办人": operator,
            "时间": ledger.now_text(),
            "来源": source,
            "摘要": str(values.get("摘要") or f"{entry.get('材料名称')} 实领 {ledger.yuan(confirmed)} 元"),
        })
        entry["实领明细"] = details
        entry["实领金额"] = round(float(entry.get("实领金额") or 0) + confirmed, 2)
        entry["待领金额"] = round(pending_amount - confirmed, 2)
        entry["最近实领时间"] = ledger.now_text()
        if entry["待领金额"] <= 0:
            entry["status"] = "已实领"
            entry["pending"] = False
            entry["待领确认状态"] = "无待领"
        else:
            entry["status"] = "部分实领"
            entry["pending"] = True
            entry["待领确认状态"] = f"待{entry.get('待领确认人') or operator}确认实际领用"
        entry["待领安排"] = (
            "" if entry["待领金额"] <= 0 else
            f"剩余 {ledger.yuan(entry['待领金额'])} 元待领，由 "
            f"{entry.get('待领确认人') or operator} 确认实际领用及费用"
        )
        return entry, (
            f"实领 {ledger.yuan(confirmed)} 元已登记在 {operator} 名下，"
            f"明细 {detail_no}；剩余待领 {ledger.yuan(entry['待领金额'])} 元"
        )

    def balance(self, entry_id: int) -> dict[str, Any] | None:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None
        repair = ledger.restore_by_id(entry.get("修复单号")) or {}
        return {
            "领用单号": entry.get("领用单号"),
            "修复单号": entry.get("修复单号"),
            "材料名称": entry.get("材料名称"),
            "申请金额": entry.get("申请金额"),
            "实领金额": entry.get("实领金额"),
            "待领金额": entry.get("待领金额"),
            "余量": entry.get("待领金额"),
            "待领确认人": entry.get("待领确认人"),
            "待领确认状态": entry.get("待领确认状态"),
            "状态": entry.get("status"),
            "实领明细": entry.get("实领明细", []),
            "当前经办人": ledger.entitlement(repair) if repair else "",
        }

    def finance_view(self, entry_id: int) -> dict[str, Any] | None:
        """财务按实际领用明细回查费用归属；未实领的待领金额不进入金额合计。"""
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None
        details = entry.get("实领明细", [])
        return {
            "领用单号": entry.get("领用单号"),
            "项目编号": entry.get("项目编号"),
            "修复单号": entry.get("修复单号"),
            "材料名称": entry.get("材料名称"),
            "申请金额": entry.get("申请金额"),
            "实领合计": round(sum(float(d.get("金额") or 0) for d in details), 2),
            "待领金额": entry.get("待领金额"),
            "经办人": entry.get("经办人"),
            "实领明细": details,
            "财务受理状态": entry.get("财务受理状态", ""),
        }

    def domain_snapshot(self) -> dict[str, Any]:
        rows = store.rows(self.MODULE)
        by_status = {
            status: sum(1 for row in rows if row.get("status") == status)
            for status in self.STATUS_ORDER
        }
        return {
            "module": self.MODULE, "entity": self.ENTITY,
            "artifact": f"{self.ENTITY}记录", "count": len(rows),
            "by_status": by_status,
            "abnormal": sum(1 for row in rows if row.get("abnormal")),
            "actual_total": round(sum(float(r.get("实领金额") or 0) for r in rows), 2),
            "pending_total": round(sum(float(r.get("待领金额") or 0) for r in rows), 2),
        }
