"""材料核销领域服务：财务按实际领用明细与工序交接回执受理、扣款。

费用归属只引用当初的实领明细和经办记录，不按交接后的接手人重算；
未实领的待领金额不进入核销，也不在首次扣款时一并算作已确认。
"""
from __future__ import annotations

from typing import Any

from app.services import ledger
from app.services.base import BaseModuleService
from app.store import store


class MaterialWriteoffService(BaseModuleService):
    MODULE = ledger.WRITEOFF
    ENTITY = "材料核销单"
    OPERATION_TERM = "受理核销"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "核销单号", "项目编号", "修复单号", "领用单号", "交接回执号",
        "经办人", "金额", "受理人", "受理时间", "扣款时间",
    ]
    REQUIRED_FIELDS = ["领用单号", "经办人"]
    STATUS_ORDER = ["草稿", "待受理", "已受理", "已扣款", "已撤回"]
    ACTION_RULES = {
        "提交核销": "待受理",
        "受理核销": "已受理",
        "确认扣款": "已扣款",
        "撤回核销": "已撤回",
    }
    NEGATIVE_ACTIONS = ["撤回核销"]

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        with store.edit_many(ledger.WRITEOFF, ledger.REQUISITION, ledger.RESTORE, ledger.HANDOVER):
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
        with store.edit_many(ledger.WRITEOFF, ledger.REQUISITION, ledger.RESTORE):
            return self._run_action(
                entry_id, action, operator=operator, role=role, amount=amount, values=values)

    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, missing

        operator = str(values.get("操作人") or "").strip()
        role = str(values.get("操作角色") or "").strip()
        error = ledger.require_finance(operator, role, "登记材料核销")
        if error:
            return None, [error]

        requisition_no = str(values.get("领用单号")).strip()
        requisition = next(
            (r for r in store.rows(ledger.REQUISITION) if str(r.get("领用单号")) == requisition_no),
            None,
        )
        if requisition is None:
            return None, [f"领用单号 {requisition_no} 不存在"]
        repair = ledger.restore_by_id(requisition.get("修复单号"))
        if repair is None:
            return None, [f"领用单 {requisition_no} 关联的修复单不存在"]
        if requisition.get("status") == "已撤回":
            return None, [f"领用单 {requisition_no} 已撤回，不能核销"]

        # 可按交接回执受理：只接受属于同一修复单、且已经生效的回执。
        receipt_no = str(values.get("交接回执号") or "").strip()
        receipt = None
        if receipt_no:
            receipt = next(
                (r for r in store.rows(ledger.HANDOVER)
                 if str(r.get("回执号")) == receipt_no and r.get("status") == "已生效"),
                None,
            )
            if receipt is None:
                return None, [f"交接回执号 {receipt_no} 不存在或尚未生效"]
            if int(receipt.get("修复单号", -1)) != int(requisition.get("修复单号", -2)):
                return None, [
                    f"交接回执 {receipt_no} 属于修复单 {receipt.get('修复单号')}，"
                    f"与领用单 {requisition_no} 的修复单不一致"
                ]

        detail_ids = [str(item) for item in (values.get("明细编号") or [])]
        if not detail_ids and values.get("实领明细"):
            detail_ids = [str(item.get("明细编号")) for item in values["实领明细"] if item.get("明细编号")]
        actual = ledger.actual_detail(requisition)
        if not actual:
            return None, [f"领用单 {requisition_no} 还没有实际领用明细，未实领金额不能核销"]
        used = self._written_off_details()
        # 未指定明细时，默认只挑还没核销过的实领明细，避免把已发生的费用重复核销。
        selectable = [d for d in actual if ledger.detail_key(d) not in used]
        selected = selectable if not detail_ids else [
            d for d in actual if str(d.get("明细编号")) in detail_ids
        ]
        if not selected:
            if detail_ids:
                return None, [f"领用单 {requisition_no} 中没有找到指定的实领明细"]
            return None, [
                f"领用单 {requisition_no} 的实领明细都已核销，未实领的待领金额不能重复核销"
            ]
        if detail_ids and len(selected) != len(detail_ids):
            return None, ["核销明细中包含领用单中不存在的实领明细"]

        # 已发生费用不能重复核销：同一实领明细只能进入一张未撤回的核销单。
        for detail in selected:
            key = ledger.detail_key(detail)
            if key in used:
                return None, [
                    f"实领明细 {detail.get('明细编号')} 已在核销单 {used[key]} 中核销，"
                    "不能重复核销"
                ]

        amount_value = round(sum(float(d.get("金额") or 0) for d in selected), 2)
        requested_operator = str(values.get("经办人") or "").strip()
        detail_operators = {str(d.get("经办人") or "").strip() for d in selected}
        if len(detail_operators) > 1:
            return None, [
                "一次核销的实领明细必须属于同一经办人，不同经办人的费用要分开核销"
            ]
        detail_operator = detail_operators.pop() if detail_operators else ""
        if requested_operator and detail_operator and requested_operator != detail_operator:
            return None, [
                f"实领明细的经办人是 {detail_operator}，不能把已发生费用改记到 "
                f"{requested_operator} 名下"
            ]
        entry_operator = requested_operator or detail_operator or requisition.get("经办人")
        if values.get("核销金额") not in (None, ""):
            given, amount_error = ledger.money(values.get("核销金额"), "核销金额")
            if amount_error:
                return None, [amount_error]
            if abs(given - amount_value) > 0.005:
                return None, [
                    f"核销金额 {ledger.yuan(given)} 元与实际领用明细合计 "
                    f"{ledger.yuan(amount_value)} 元不一致；未实领的待领金额不能算入核销"
                ]

        rows = store.rows(self.MODULE)
        entry = {
            "id": ledger.next_id(rows),
            "核销单号": str(values.get("核销单号") or ledger.next_no(rows, "核销单号", "HX")),
            "项目编号": requisition.get("项目编号", ""),
            "项目名称": requisition.get("项目名称", ""),
            "修复单号": requisition.get("修复单号"),
            "领用单号": requisition_no,
            "交接回执号": receipt_no,
            "关联交接回执": [receipt_no] if receipt_no else [],
            "经办人": str(entry_operator).strip(),
            "金额": amount_value,
            "核销明细": [
                {
                    "明细编号": d.get("明细编号"),
                    "金额": d.get("金额"),
                    "经办人": d.get("经办人"),
                    "实领时间": d.get("时间"),
                    "领用单号": requisition_no,
                }
                for d in selected
            ],
            "待领金额": float(requisition.get("待领金额") or 0),
            "受理人": "",
            "受理时间": "",
            "扣款时间": "",
            "创建人": operator,
            "创建时间": ledger.now_text(),
            "status": "草稿",
            "pending": True,
            "abnormal": False,
        }
        rows.append(entry)
        return entry, []

    @staticmethod
    def _written_off_details() -> dict[tuple, str]:
        used: dict[tuple, str] = {}
        for row in store.rows(ledger.WRITEOFF):
            if row.get("status") == "已撤回":
                continue
            for detail in row.get("核销明细") or []:
                used[ledger.detail_key(detail)] = str(row.get("核销单号"))
        return used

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
        if action == "提交核销":
            if entry.get("status") not in ("草稿", "待受理"):
                return None, f"核销单 {entry_id} 当前状态为 {entry.get('status')}，不能提交"
            if not operator_text or operator_text != entry.get("经办人"):
                return None, (
                    f"提交核销只能由原经办人 {entry.get('经办人')} 提交，"
                    f"{operator_text or '未提供操作人'} 无权操作"
                )
            entry["status"] = "待受理"
            entry["pending"] = True
            return entry, f"核销单 {entry_id} 已提交，待财务受理"

        if action == "受理核销":
            error = ledger.require_finance(operator, role, "受理核销")
            if error:
                return None, error
            if entry.get("status") not in ("待受理", "已受理"):
                return None, f"核销单 {entry_id} 当前状态为 {entry.get('status')}，请先提交核销"
            if entry.get("status") == "已受理":
                # 重复受理幂等：不重复生成受理事实，也不改金额。
                return entry, (
                    f"核销单 {entry_id} 已由 {entry.get('受理人')} 于 "
                    f"{entry.get('受理时间')} 受理，无需重复受理；金额 {ledger.yuan(float(entry['金额']))} 元"
                )
            entry["status"] = "已受理"
            entry["pending"] = False
            entry["受理人"] = operator_text
            entry["受理时间"] = ledger.now_text()
            entry["财务受理状态"] = "已受理"
            return entry, (
                f"核销单 {entry_id} 已受理，按实际领用明细核销 "
                f"{ledger.yuan(float(entry['金额']))} 元；尚未扣款，待领金额不纳入本次核销"
            )

        if action == "确认扣款":
            error = ledger.require_finance(operator, role, "确认扣款")
            if error:
                return None, error
            if entry.get("status") not in ("已受理", "已扣款"):
                return None, f"核销单 {entry_id} 尚未受理，不能扣款"
            if entry.get("status") == "已扣款":
                return entry, (
                    f"核销单 {entry_id} 已于 {entry.get('扣款时间')} 完成扣款 "
                    f"{ledger.yuan(float(entry['金额']))} 元，无需重复扣款"
                )
            # 扣款前再校验一次：金额只能是核销明细合计，绝不含未实领的待领金额。
            detail_total = round(
                sum(float(d.get("金额") or 0) for d in entry.get("核销明细") or []), 2)
            if abs(detail_total - float(entry.get("金额") or 0)) > 0.005:
                return None, "核销金额与实领明细不一致，不能扣款"
            entry["status"] = "已扣款"
            entry["pending"] = False
            entry["扣款时间"] = ledger.now_text()
            return entry, (
                f"核销单 {entry_id} 已完成扣款 {ledger.yuan(detail_total)} 元；"
                f"未实领的待领金额 {ledger.yuan(float(entry.get('待领金额') or 0))} 元仍待确认"
            )

        if action == "撤回核销":
            if entry.get("status") not in ("草稿", "待受理"):
                return None, f"核销单 {entry_id} 已受理或已扣款，已登记事实不能撤回"
            if not operator_text or operator_text != entry.get("创建人"):
                return None, f"撤回核销只能由登记人 {entry.get('创建人')} 办理"
            entry["status"] = "已撤回"
            entry["pending"] = False
            entry["abnormal"] = True
            return entry, f"核销单 {entry_id} 已撤回，对应实领明细可重新核销"
        return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

    def receipt_view(self, receipt_no: str) -> dict[str, Any] | None:
        """经费项目页按工序交接回执查看可受理的实际材料核销。

        实际领用明细从领用台账实时读取，不用交接时的快照：接手人后来
        确认的实领（例如剩余 40 元）也要能进入核销视图。已完成工作、
        剩余工序和原经办人的在途核销取自回执记录，保持交接时的事实。
        """
        receipt = next(
            (r for r in store.rows(ledger.HANDOVER)
             if str(r.get("回执号")) == receipt_no and r.get("status") == "已生效"),
            None,
        )
        if receipt is None:
            return None
        used = self._written_off_details()
        current: list[dict[str, Any]] = []
        pending_now: list[dict[str, Any]] = []
        for req in ledger.requisitions_of(receipt.get("修复单号")):
            for detail in ledger.actual_detail(req):
                current.append({
                    "明细编号": detail.get("明细编号"),
                    "领用单号": req.get("领用单号"),
                    "材料名称": req.get("材料名称"),
                    "金额": detail.get("金额"),
                    "经办人": detail.get("经办人"),
                    "实领时间": detail.get("时间"),
                })
            if float(req.get("待领金额") or 0) > 0:
                pending_now.append({
                    "领用单号": req.get("领用单号"),
                    "材料名称": req.get("材料名称"),
                    "金额": float(req.get("待领金额") or 0),
                    "待领确认人": req.get("待领确认人"),
                    "待领确认状态": req.get("待领确认状态"),
                })
        return {
            "交接回执号": receipt_no,
            "修复单号": receipt.get("修复单号"),
            "项目编号": receipt.get("项目编号"),
            "原经办人": receipt.get("原经办人"),
            "接手人": receipt.get("接手人"),
            "实际领用材料": receipt.get("实际领用材料", []),
            "当前实领明细": current,
            "实际领用合计": round(sum(float(d.get("金额") or 0) for d in current), 2),
            "待领项": pending_now,
            "交接时待领项": receipt.get("待领项", []),
            "在途核销": receipt.get("在途核销", []),
            "已完成工作": receipt.get("已完成工作", []),
            "剩余工序": receipt.get("剩余工序", []),
            "生效时间": receipt.get("生效时间"),
            "可受理核销明细": [
                d for d in current if ledger.detail_key(d) not in used
            ],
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
            "written_off_total": round(
                sum(float(r.get("金额") or 0) for r in rows
                    if r.get("status") in ("已受理", "已扣款")), 2),
            "deducted_total": round(
                sum(float(r.get("金额") or 0) for r in rows if r.get("status") == "已扣款"), 2),
        }
