"""工序交接与材料台账专用接口：回执、领用余量、财务回查、经费项目受理视图。"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException

from app.services import ledger
from app.services.grant import GrantService
from app.services.handover import HandoverService
from app.services.requisition import MaterialRequisitionService
from app.services.writeoff import MaterialWriteoffService
from app.store import store

router = APIRouter(prefix="/api", tags=["工序交接与材料"])

handover_svc = HandoverService()
requisition_svc = MaterialRequisitionService()
writeoff_svc = MaterialWriteoffService()
grant_svc = GrantService()


@router.get("/repair/{repair_id}/handover-receipt")
def handover_receipt(repair_id: int) -> dict[str, Any]:
    """按修复单取得工序交接回执。

    已生效时返回最新回执；尚在办理时返回当前待办交接单（无回执号），
    调用方据此区分“已生效”和“待接手”。
    """
    record = handover_svc.receipt_for_repair(repair_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"修复单 {repair_id} 尚无工序交接记录")
    return {
        "修复单号": repair_id,
        "已生效": record.get("status") == "已生效",
        "回执号": record.get("回执号") or "",
        "交接单": record,
    }


@router.get("/repair/{repair_id}/materials")
def repair_materials(repair_id: int) -> dict[str, Any]:
    """工序材料视图：已完成工作、实际领用、剩余工序与待领项分开呈现。"""
    repair = ledger.restore_by_id(repair_id)
    if repair is None:
        raise HTTPException(status_code=404, detail=f"修复单 {repair_id} 不存在或已归档")
    requisitions = ledger.requisitions_of(repair_id)
    writeoffs = ledger.writeoffs_of(repair_id)
    return {
        "修复单号": repair_id,
        "古籍编号": repair.get("古籍编号"),
        "项目编号": repair.get("项目编号"),
        "原修复师": repair.get("修复师"),
        "当前经办人": ledger.entitlement(repair),
        "财务确认人": ledger.finance_owner(repair),
        "交接回执号": repair.get("交接回执号", ""),
        "已完成工作": repair.get("已完成工作", []),
        "剩余工序": repair.get("剩余工序", []),
        "实际领用材料": [
            {
                "领用单号": req.get("领用单号"),
                "材料名称": req.get("材料名称"),
                "实领金额": req.get("实领金额"),
                "待领金额": req.get("待领金额"),
                "待领确认人": req.get("待领确认人"),
                "待领确认状态": req.get("待领确认状态"),
                "实领明细": req.get("实领明细", []),
            }
            for req in requisitions
        ],
        "核销记录": [
            {
                "核销单号": row.get("核销单号"),
                "状态": row.get("status"),
                "金额": row.get("金额"),
                "经办人": row.get("经办人"),
                "受理人": row.get("受理人"),
                "扣款时间": row.get("扣款时间"),
                "核销明细": row.get("核销明细", []),
            }
            for row in writeoffs
        ],
        "当前状态": repair.get("当前状态"),
    }


@router.get("/material/{requisition_id}/balance")
def material_balance(requisition_id: int) -> dict[str, Any]:
    """领用记录余量视图，供接手人查看剩余待领。"""
    view = requisition_svc.balance(requisition_id)
    if view is None:
        raise HTTPException(status_code=404, detail=f"领用单 {requisition_id} 不存在")
    return view


@router.get("/material/{requisition_id}/finance")
def material_finance(requisition_id: int) -> dict[str, Any]:
    """财务按原实领明细回查费用归属，他人不能改动已登记事实。"""
    view = requisition_svc.finance_view(requisition_id)
    if view is None:
        raise HTTPException(status_code=404, detail=f"领用单 {requisition_id} 不存在")
    writeoffs = [
        {
            "核销单号": row.get("核销单号"),
            "状态": row.get("status"),
            "金额": row.get("金额"),
            "经办人": row.get("经办人"),
            "受理人": row.get("受理人"),
            "扣款时间": row.get("扣款时间"),
        }
        for row in store.rows(ledger.WRITEOFF)
        if str(row.get("领用单号")) == str(view.get("领用单号"))
    ]
    view["核销记录"] = writeoffs
    return view


@router.get("/material/writeoff/receipt/{receipt_no}")
def writeoff_by_receipt(receipt_no: str) -> dict[str, Any]:
    """经费项目页按工序交接回执受理实际材料核销的视图。"""
    view = writeoff_svc.receipt_view(receipt_no)
    if view is None:
        raise HTTPException(status_code=404, detail=f"交接回执 {receipt_no} 不存在或尚未生效")
    return view


@router.get("/repair/{repair_id}/finance-view")
def repair_finance_view(repair_id: int) -> dict[str, Any]:
    """经费项目页的修复单级视图：在途核销、实际领用、待领责任人一并可回查。"""
    repair = ledger.restore_by_id(repair_id)
    if repair is None:
        raise HTTPException(status_code=404, detail=f"修复单 {repair_id} 不存在或已归档")
    requisitions = ledger.requisitions_of(repair_id)
    writeoffs = ledger.writeoffs_of(repair_id)
    effective = ledger.effective_handover(repair_id)
    return {
        "修复单号": repair_id,
        "项目编号": repair.get("项目编号", ""),
        "古籍编号": repair.get("古籍编号"),
        "原经办人": repair.get("修复师"),
        "当前经办人": ledger.entitlement(repair),
        "财务确认人": ledger.finance_owner(repair),
        "交接回执号": repair.get("交接回执号", ""),
        "交接历史": repair.get("交接历史", []),
        "已完成工作": repair.get("已完成工作", []),
        "剩余工序": repair.get("剩余工序", []),
        "实际领用": [
            {
                "领用单号": req.get("领用单号"),
                "材料名称": req.get("材料名称"),
                "实领金额": req.get("实领金额"),
                "待领金额": req.get("待领金额"),
                "待领确认人": req.get("待领确认人"),
                "待领确认状态": req.get("待领确认状态"),
                "待领移交历史": req.get("待领移交历史", []),
                "实领明细": req.get("实领明细", []),
            }
            for req in requisitions
        ],
        "在途核销": [
            {
                "核销单号": row.get("核销单号"),
                "状态": row.get("status"),
                "金额": row.get("金额"),
                "经办人": row.get("经办人"),
                "受理人": row.get("受理人"),
                "受理时间": row.get("受理时间"),
                "扣款时间": row.get("扣款时间"),
                "关联交接回执": row.get("关联交接回执", []),
                "核销明细": row.get("核销明细", []),
            }
            for row in writeoffs
        ],
        "已生效交接": effective,
    }
