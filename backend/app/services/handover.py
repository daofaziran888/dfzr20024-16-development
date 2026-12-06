"""工序交接领域服务：按修复单发起、双方确认、生成唯一生效回执。

核心约束：
- 一份未完成的工序同一时刻只有一个当前经办人，待接手期间不允许再发起另一份交接；
- 原交接申请中断后重复提交，复用同一条交接单，不重复生成生效回执；
- 交接只引用实际领用明细与当时的经办记录，不把原经办人已执行的事实改记到接手人名下；
- 实际领用材料和剩余待领项分开记录：已发生的费用留在原经办人，剩余待领明确新的确认人。
"""
from __future__ import annotations

from typing import Any

from app.services import ledger
from app.services.base import BaseModuleService
from app.store import store


def _as_list(value: Any) -> list[str]:
    if isinstance(value, (list, tuple)):
        return [str(item).strip() for item in value if str(item).strip()]
    text = str(value or "").replace("；", ";").replace("，", ",")
    parts: list[str] = []
    for segment in text.replace(";", ",").split(","):
        parts.extend(part.strip() for part in segment.split("、") if part.strip())
    return parts


class HandoverService(BaseModuleService):
    MODULE = ledger.HANDOVER
    ENTITY = "工序交接单"
    OPERATION_TERM = "接手确认"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "回执号", "修复单号", "古籍编号", "原经办人", "接手人", "状态",
        "已完成工作", "实际领用材料", "剩余工序", "当前经办人", "发起时间", "生效时间",
    ]
    REQUIRED_FIELDS = ["修复单号", "接手人"]
    STATUS_ORDER = ["草稿", "待接手", "交接中断", "已生效", "已撤回"]
    ACTION_RULES = {
        "原经办人确认": "待接手",
        "提交交接申请": "待接手",
        "重新提交": "待接手",
        "接手确认": "已生效",
        "中断交接": "交接中断",
        "撤回交接申请": "已撤回",
    }
    NEGATIVE_ACTIONS = ["中断交接", "撤回交接申请"]

    # 覆盖基类：交接要同时检查修复单和材料台账，必须放在一个事务里。
    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        with store.edit_many(ledger.HANDOVER, ledger.RESTORE, ledger.REQUISITION, ledger.WRITEOFF):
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
        with store.edit_many(ledger.HANDOVER, ledger.RESTORE, ledger.REQUISITION, ledger.WRITEOFF):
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
        if repair.get("status") in ("草稿", "待确认", "已撤回"):
            return None, [f"修复单 {repair['id']} 状态为 {repair.get('status')}，不能发起工序交接"]

        original = str(values.get("原经办人") or ledger.entitlement(repair)).strip()
        if not original:
            return None, ["修复单没有登记修复师或当前经办人，无法确定交接原经办人"]
        receiver = str(values.get("接手人") or "").strip()
        if not receiver:
            return None, ["接手人不能为空"]
        if receiver == original:
            return None, [f"接手人不能与原经办人相同（{original}）"]

        current = ledger.entitlement(repair)
        if current != original:
            return None, [
                f"修复单当前经办人是 {current}，{original} 无权再发起交接"
            ]

        open_rows = ledger.open_handovers_of(repair["id"])
        if open_rows:
            existing = open_rows[0]
            if existing.get("接手人") == receiver and existing.get("原经办人") == original:
                # 中断后重复提交：复用同一条交接单，回执号保持不变。
                return existing, []
            return None, [
                f"修复单 {repair['id']} 已有未完成的交接申请（交接单 {existing['id']}，"
                f"接手人 {existing.get('接手人')}），同一时刻只能有一个当前经办人"
            ]

        # 原经办人最近这次申请已中断且是同一接手人：复用该记录重新提交，
        # 不另起一条，将来也只生成一次生效回执。
        interrupted = [
            row for row in store.rows(self.MODULE)
            if int(row.get("修复单号", -1)) == int(repair["id"])
            and row.get("status") == ledger.INTERRUPTED_HANDOVER_STATUS
            and row.get("原经办人") == original
            and row.get("接手人") == receiver
        ]
        if interrupted:
            return max(interrupted, key=lambda r: int(r.get("id", 0))), []

        # 已经生效且当前经办人仍是该接手人：重复提交不再生成第二份回执。
        effective = ledger.effective_handover(repair["id"])
        if (
            effective
            and effective.get("接手人") == receiver
            and effective.get("原经办人") == original
            and ledger.entitlement(repair) == receiver
        ):
            return effective, []

        remaining = _as_list(values.get("剩余工序")) or _as_list(repair.get("剩余工序"))
        if not remaining:
            return None, ["修复单没有剩余工序，已完成工序不能交接"]

        completed = _as_list(values.get("已完成工作"))
        if not completed:
            completed = _as_list(repair.get("已完成工作")) or _as_list(repair.get("当前状态"))
        actual, pending, in_flight = self._snapshot_materials(repair["id"], original, receiver)

        rows = store.rows(self.MODULE)
        entry = {
            "id": ledger.next_id(rows),
            "回执号": "",
            "修复单号": repair["id"],
            "项目编号": repair.get("项目编号", ""),
            "古籍编号": repair.get("古籍编号", ""),
            "原经办人": original,
            "接手人": receiver,
            "当前经办人": original,
            "已完成工作": completed,
            "剩余工序": remaining,
            "实际领用材料": actual,
            "待领项": pending,
            "在途核销": in_flight,
            "交接说明": str(values.get("交接说明") or "").strip(),
            "发起时间": ledger.now_text(),
            "提交时间": "",
            "生效时间": "",
            "中断时间": "",
            "中断原因": "",
            "提交次数": 0,
            "转交核销单号": [],
            "status": "草稿",
            "pending": True,
            "abnormal": False,
        }
        rows.append(entry)
        return entry, []

    def _snapshot_materials(
        self, repair_id: int, original: str, receiver: str
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        """快照实际领用、待领项和在途核销；只引用明细，不改写经办归属。"""
        actual: list[dict[str, Any]] = []
        pending: list[dict[str, Any]] = []
        in_flight: list[dict[str, Any]] = []
        for req in ledger.requisitions_of(repair_id):
            name = req.get("材料名称", "")
            for detail in ledger.actual_detail(req):
                actual.append({
                    "明细编号": detail.get("明细编号"),
                    "领用单号": req.get("领用单号"),
                    "材料名称": name,
                    "金额": detail.get("金额"),
                    "经办人": detail.get("经办人"),
                    "实领时间": detail.get("时间"),
                    "来源": detail.get("来源"),
                })
            if float(req.get("待领金额") or 0) > 0:
                previous = str(req.get("待领确认人") or req.get("经办人") or original)
                pending.append({
                    "领用单号": req.get("领用单号"),
                    "材料名称": name,
                    "金额": float(req.get("待领金额") or 0),
                    "原确认人": previous if previous != receiver else original,
                    "待领确认人": receiver,
                    "待领确认状态": "待接手人确认",
                    "原领用经办人": req.get("经办人"),
                })
        for writeoff in ledger.writeoffs_of(repair_id):
            if writeoff.get("status") in ("已受理", "已扣款"):
                in_flight.append({
                    "核销单号": writeoff.get("核销单号"),
                    "状态": writeoff.get("status"),
                    "金额": writeoff.get("金额"),
                    "经办人": writeoff.get("经办人"),
                    "受理人": writeoff.get("受理人"),
                    "扣款时间": writeoff.get("扣款时间"),
                    "核销明细": writeoff.get("核销明细", []),
                })
        return actual, pending, in_flight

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

        if action in ("原经办人确认", "提交交接申请"):
            if entry.get("status") not in ("草稿", "交接中断"):
                return None, f"交接单 {entry_id} 当前状态为 {entry.get('status')}，不能提交"
            error = ledger.require_operator(operator, entry["原经办人"], "提交交接申请")
            if error:
                return None, error
            return self._submit(entry)
        if action == "重新提交":
            if entry.get("status") != "交接中断":
                return None, f"交接单 {entry_id} 当前状态为 {entry.get('status')}，无需重新提交"
            error = ledger.require_operator(operator, entry["原经办人"], "重新提交交接申请")
            if error:
                return None, error
            return self._submit(entry)
        if action == "接手确认":
            # 中断的申请必须先重新提交，接手人才能确认，避免中断状态被直接推进。
            if entry.get("status") != "待接手":
                return None, f"交接单 {entry_id} 当前状态为 {entry.get('status')}，不能接手确认"
            error = ledger.require_operator(operator, entry["接手人"], "接手确认")
            if error:
                return None, error
            return self._confirm(entry, values)
        if action in ("中断交接", "撤回交接申请"):
            if entry.get("status") not in ("草稿", "待接手", "交接中断"):
                return None, f"交接单 {entry_id} 已经生效，不能{action}"
            operator_text = str(operator or "").strip()
            if not operator_text:
                return None, f"{action}需要经办人身份，请提供操作人"
            if operator_text not in (entry.get("原经办人"), entry.get("接手人")):
                return None, f"{action}只能由原经办人 {entry.get('原经办人')} 或接手人 {entry.get('接手人')} 办理"
            entry["status"] = self.ACTION_RULES[action]
            entry["pending"] = False
            entry["abnormal"] = action == "中断交接"
            entry["中断时间"] = ledger.now_text()
            entry["中断原因"] = str(values.get("中断原因") or "").strip()
            return entry, f"交接单 {entry_id} 已{action}"
        return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

    def _submit(self, entry: dict[str, Any]) -> tuple[dict[str, Any] | None, str]:
        entry["status"] = "待接手"
        entry["pending"] = True
        entry["abnormal"] = False
        entry["提交时间"] = ledger.now_text()
        entry["提交次数"] = int(entry.get("提交次数") or 0) + 1
        return entry, (
            f"交接申请已提交，等待 {entry.get('接手人')} 接手确认；"
            f"交接单 {entry.get('id')} 提交次数 {entry['提交次数']}"
        )

    def _confirm(
        self, entry: dict[str, Any], values: dict[str, Any]
    ) -> tuple[dict[str, Any] | None, str]:
        repair = ledger.restore_by_id(entry.get("修复单号"))
        if repair is None:
            return None, f"修复单 {entry.get('修复单号')} 不存在或已归档"
        if ledger.entitlement(repair) != entry.get("原经办人"):
            return None, (
                f"修复单当前经办人已变更为 {ledger.entitlement(repair)}，"
                f"本次交接不能生效"
            )
        if entry.get("status") != "待接手":
            return None, f"交接单 {entry.get('id')} 当前状态为 {entry.get('status')}，不能接手确认"

        # 回执只在首次生效时生成一次；中断后重复提交也沿用同一条记录。
        receipt_no = str(entry.get("回执号") or "").strip()
        if not receipt_no:
            receipt_no = ledger.next_no(store.rows(self.MODULE), "回执号", "HQ")
        entry["回执号"] = receipt_no
        entry["status"] = "已生效"
        entry["pending"] = False
        entry["abnormal"] = False
        entry["生效时间"] = ledger.now_text()
        entry["当前经办人"] = entry["接手人"]
        entry["接手确认说明"] = str(values.get("接手确认说明") or "").strip()

        # 重新取快照：确认时已存在的实际明细都保留各自的经办人。
        actual, pending, in_flight = self._snapshot_materials(
            repair["id"], entry["原经办人"], entry["接手人"])
        entry["实际领用材料"] = actual
        entry["待领项"] = pending
        entry["在途核销"] = in_flight
        entry["转交核销单号"] = [row.get("核销单号") for row in in_flight]

        # 修复单只保存原修复师；当前经办人交给接手人，已执行事实留在历史里。
        repair["当前经办人"] = entry["接手人"]
        repair["交接回执号"] = receipt_no
        repair["最近交接时间"] = entry["生效时间"]
        history = list(repair.get("交接历史") or [])
        history.append({
            "回执号": receipt_no,
            "交接单": entry["id"],
            "原经办人": entry["原经办人"],
            "接手人": entry["接手人"],
            "已完成工作": list(entry.get("已完成工作") or []),
            "实际领用材料": list(entry.get("实际领用材料") or []),
            "在途核销": list(entry.get("在途核销") or []),
            "生效时间": entry["生效时间"],
        })
        repair["交接历史"] = history
        if history:
            repair["当前状态"] = f"已交接至{entry['接手人']}，剩余：" + "、".join(entry.get("剩余工序") or [])

        # 剩余待领项改由接手人确认实际领用及费用；已实领明细和已受理核销保持原经办人。
        for req in ledger.requisitions_of(repair["id"]):
            if float(req.get("待领金额") or 0) <= 0:
                continue
            previous = str(req.get("待领确认人") or req.get("经办人") or entry["原经办人"])
            req["原待领确认人"] = previous
            req["待领确认人"] = entry["接手人"]
            req["待领确认状态"] = "待接手人确认实际领用"
            req["待领安排"] = (
                f"剩余 {ledger.yuan(float(req['待领金额']))} 元原由 {previous} 待领，"
                f"交接回执 {receipt_no} 后由 {entry['接手人']} 确认实际领用及费用"
            )
            transfers = list(req.get("待领移交历史") or [])
            transfers.append({
                "回执号": receipt_no,
                "从": previous,
                "到": entry["接手人"],
                "待领金额": float(req.get("待领金额") or 0),
                "时间": entry["生效时间"],
            })
            req["待领移交历史"] = transfers

        # 在途核销只回挂交接回执，不改变原经办人已实际领用的金额和明细。
        for writeoff in ledger.writeoffs_of(repair["id"]):
            if writeoff.get("status") not in ("已受理", "已扣款"):
                continue
            linked = list(writeoff.get("关联交接回执") or [])
            if receipt_no not in linked:
                linked.append(receipt_no)
            writeoff["关联交接回执"] = linked
        return entry, (
            f"工序交接已生效，回执号 {receipt_no}；当前经办人 {entry['接手人']}，"
            f"原经办人 {entry['原经办人']} 的已实领材料与在途核销保持原记录"
        )

    def receipt_for_repair(self, repair_id: int) -> dict[str, Any] | None:
        """按修复单取最新生效回执；未生效时返回当前待办交接单。"""
        repair = ledger.restore_by_id(repair_id)
        if repair is None:
            return None
        effective = ledger.effective_handover(repair_id)
        if effective:
            return effective
        open_rows = ledger.open_handovers_of(repair_id)
        return max(open_rows, key=lambda r: int(r.get("id", 0)), default=None)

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
            "effective_receipts": sum(1 for row in rows if row.get("status") == "已生效"),
        }
