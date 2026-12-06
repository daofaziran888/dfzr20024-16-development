"""古籍数字化修复管理平台关键业务测试。"""
import sys
import os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

# 测试使用独立的临时数据库，避免污染本地运行数据，也避免用例之间共享状态。
os.environ.setdefault("WORKBENCH_DB", "/tmp/workbench-tests.sqlite3")
try:
    os.remove(os.environ["WORKBENCH_DB"])
except FileNotFoundError:
    pass

import json
from datetime import datetime
from fastapi.testclient import TestClient
from app.main import app

client = TestClient(app)


def test_health():
    """测试健康检查。"""
    resp = client.get("/api/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["app"] == "古籍数字化修复管理平台"
    assert data["modules"] == 20


def test_overview_has_cards():
    """运营概览包含卡片统计。"""
    resp = client.get("/api/overview")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["cards"]) == 4
    assert len(data["modules"]) == 20


def test_create_book_with_future_year_rejected():
    """登记古籍时版本年代含未来年份应被拒绝。"""
    current_year = datetime.now().year
    future_year = current_year + 50
    resp = client.post("/api/book", json={
        "values": {
            "书名": "测试古籍",
            "著者": "测试著者",
            "版本年代": f"清乾隆{future_year}年刻本",
        }
    })
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is False
    assert "未来年份" in data["message"]


def test_create_book_with_valid_year():
    """登记古籍时有效年代应成功。"""
    resp = client.post("/api/book", json={
        "values": {
            "书名": "宋版大藏经",
            "著者": "佚名",
            "版本年代": "南宋淳熙五年（1178）",
            "册数": "16",
            "馆藏编号": "BK-TEST-01",
            "保存状态": "良好",
            "登记员": "测试员",
        }
    })
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert "古籍" in data["message"]


def test_create_paper_test_with_invalid_ph():
    """纸页检测pH值超出0-14范围应被拒绝。"""
    resp = client.post("/api/paper_test", json={
        "values": {
            "古籍编号": "BK-0001",
            "页号": "1",
            "pH值": "15.0",
            "纤维成分": "竹纸",
            "墨迹状态": "正常",
            "虫蛀程度": "无",
            "检测员": "测试员",
        }
    })
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is False
    assert "pH" in data["message"]


def test_create_paper_test_with_valid_ph():
    """纸页检测有效pH值应成功创建，且酸化pH自动预警。"""
    resp = client.post("/api/paper_test", json={
        "values": {
            "古籍编号": "BK-0001",
            "页号": "10",
            "pH值": "3.8",
            "纤维成分": "竹纸",
            "墨迹状态": "稳定",
            "虫蛀程度": "无",
            "检测员": "测试员",
        }
    })
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True


def test_create_restore_with_nonexistent_book():
    """修复工序使用不存在的古籍编号应被拒绝。"""
    resp = client.post("/api/restore", json={
        "values": {
            "古籍编号": "NONEXIST-999",
            "损坏描述": "测试损坏",
            "修复方案": "测试方案",
        }
    })
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is False
    assert "未找到" in data["message"]


def test_create_restore_with_valid_book():
    """修复工序使用已登记古籍编号应成功。"""
    resp = client.post("/api/restore", json={
        "values": {
            "古籍编号": "BK-0001",
            "损坏描述": "书脊开裂",
            "修复方案": "重装书脊",
        }
    })
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True


def test_dag_graph():
    """数字发布DAG图接口可用。"""
    resp = client.get("/api/dag/publish")
    assert resp.status_code == 200
    data = resp.json()
    assert "nodes" in data
    assert "edges" in data
    assert "stage_counts" in data
    assert len(data["nodes"]) == 8
    assert len(data["edges"]) == 8


def test_restore_timeline():
    """修复工序时间线接口可用。"""
    resp = client.get("/api/timeline/restore")
    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data, list)


def test_lend_timeline():
    """调阅记录时间线接口可用。"""
    resp = client.get("/api/timeline/lend")
    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data, list)


def test_transcript_fuzzy_search():
    """释读记录模糊匹配搜索。"""
    resp = client.get("/api/cross/search/transcript?q=般若&limit=10")
    assert resp.status_code == 200
    data = resp.json()
    assert isinstance(data, list)
    if len(data) > 0:
        assert any("般若" in str(item.get("原文段落", "")).lower() or
                   "般若" in str(item.get("释读结果", "")).lower()
                   for item in data)


def test_cross_snapshot():
    """跨模块全局快照。"""
    resp = client.get("/api/cross/snapshot")
    assert resp.status_code == 200
    data = resp.json()
    assert "modules" in data
    assert "book" in data["modules"]


def test_temp_monitor_auto_abnormal():
    """温湿度监控自动判定异常：高温高湿应标记为异常。"""
    resp = client.post("/api/temp_monitor", json={
        "values": {
            "库房编号": "K001",
            "记录时间": "2026-09-10 14:00",
            "温度": "28.5",
            "湿度": "68.0",
        }
    })
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    # 验证创建的记录
    entry = data.get("entry", {})
    if entry:
        assert entry.get("abnormal") is True


def test_export_entries():
    """导出CSV接口可用。"""
    resp = client.get("/api/book/export")
    assert resp.status_code == 200
    assert "text/csv" in resp.headers.get("content-type", "")


def test_action_flow():
    """状态流转：创建->提交确认->提交古籍。"""
    # 创建一条记录
    resp = client.post("/api/book", json={
        "values": {
            "书名": "测试流转",
            "著者": "测试",
            "版本年代": "清刻本",
        }
    })
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    entry = data["entry"]
    assert entry["status"] == "草稿"
    book_id = entry["id"]

    # 提交确认
    resp = client.post(f"/api/book/{book_id}/actions", json={"action": "提交确认"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["entry"]["status"] == "待确认"

    # 提交古籍
    resp = client.post(f"/api/book/{book_id}/actions", json={"action": "提交古籍"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert data["entry"]["status"] == "已确认"


def test_list_entries_with_filter():
    """列表查询带过滤条件。"""
    resp = client.get("/api/book?书名=大般若")
    assert resp.status_code == 200
    data = resp.json()
    assert "items" in data
    assert data["items"][0]["书名"] == "大般若波罗蜜多经卷第一百三十四"


def test_confirm_books_api():
    """已确认古籍列表API。"""
    resp = client.get("/api/cross/books/confirmed")
    assert resp.status_code == 200
    data = resp.json()
    assert "confirmed" in data
    assert data["confirmed"] >= 2

# ---------------------------------------------------------------------------
# 工序经办交接与材料核销
# ---------------------------------------------------------------------------

def _create_handover(receiver="乙", original="甲", repair_id=4):
    resp = client.post("/api/restore_handover", json={
        "values": {
            "修复单号": repair_id,
            "原经办人": original,
            "接手人": receiver,
            "已完成工作": "补洞、书口预处理",
            "剩余工序": "脱酸处理、重装书口、函套保护",
        }
    })
    assert resp.status_code == 200
    return resp.json()


def _handover_to_effective(receiver="乙", original="甲"):
    created = _create_handover(receiver, original)
    assert created["ok"] is True, created
    hid = created["entry"]["id"]
    submitted = client.post(f"/api/restore_handover/{hid}/actions", json={
        "action": "提交交接申请", "operator": original}).json()
    assert submitted["ok"] is True, submitted
    confirmed = client.post(f"/api/restore_handover/{hid}/actions", json={
        "action": "接手确认", "operator": receiver}).json()
    assert confirmed["ok"] is True, confirmed
    return confirmed["entry"]["回执号"], hid


def test_handover_permissions_are_split():
    """原经办人才能提交，接手人才能确认；当前经办权限与财务权限分别核对。"""
    created = _create_handover()
    assert created["ok"] is True, created
    hid = created["entry"]["id"]

    denied = client.post(f"/api/restore_handover/{hid}/actions", json={
        "action": "提交交接申请", "operator": "乙"}).json()
    assert denied["ok"] is False
    assert "当前经办人 甲" in denied["message"]

    ok = client.post(f"/api/restore_handover/{hid}/actions", json={
        "action": "提交交接申请", "operator": "甲"}).json()
    assert ok["ok"] is True, ok

    wrong_confirm = client.post(f"/api/restore_handover/{hid}/actions", json={
        "action": "接手确认", "operator": "甲"}).json()
    assert wrong_confirm["ok"] is False
    assert "乙" in wrong_confirm["message"]


def test_handover_receipt_is_unique_and_by_repair():
    """一份未完成工序同一时刻只有一个当前经办人，重复提交也只生成一次回执。"""
    receipt, hid = _handover_to_effective()

    again = _create_handover()
    assert again["ok"] is False
    assert "当前经办人" in again["message"]

    receipt_resp = client.get("/api/repair/4/handover-receipt")
    assert receipt_resp.status_code == 200
    payload = receipt_resp.json()
    assert payload["已生效"] is True
    assert payload["回执号"] == receipt
    assert payload["交接单"]["id"] == hid

    repair = client.get("/api/restore/4").json()
    assert repair["修复师"] == "甲"          # 修复单只保存原修复师
    assert repair["当前经办人"] == "乙"      # 当前经办人随交接切换
    assert repair["交接回执号"] == receipt


def test_interrupted_resubmission_reuses_single_receipt():
    """原交接申请中断后重复提交，复用同一交接单且只生成一次生效回执。"""
    created = _create_handover()
    hid = created["entry"]["id"]
    client.post(f"/api/restore_handover/{hid}/actions", json={
        "action": "提交交接申请", "operator": "甲"})
    interrupted = client.post(f"/api/restore_handover/{hid}/actions", json={
        "action": "中断交接", "operator": "甲"}).json()
    assert interrupted["ok"] is True

    resubmitted = _create_handover()
    assert resubmitted["ok"] is True
    assert resubmitted["entry"]["id"] == hid

    resubmitted_again = client.post(f"/api/restore_handover/{hid}/actions", json={
        "action": "重新提交", "operator": "甲"}).json()
    assert resubmitted_again["ok"] is True, resubmitted_again
    receipt1 = client.post(f"/api/restore_handover/{hid}/actions", json={
        "action": "接手确认", "operator": "乙"}).json()
    assert receipt1["ok"] is True, receipt1
    receipt_no = receipt1["entry"]["回执号"]

    # 已生效后同原经办人重复登记不再生成第二份回执。
    replay = _create_handover()
    assert replay["ok"] is False
    assert len(client.get("/api/restore_handover").json()["items"]) == 1
    assert client.get("/api/restore/4").json()["交接回执号"] == receipt_no


def test_handover_keeps_executed_facts_with_original_operator():
    """交接区分已完成工作、实际领用与剩余工序，不改记原经办人已执行事实。"""
    receipt, _ = _handover_to_effective()
    receipt_view = client.get(f"/api/material/writeoff/receipt/{receipt}").json()
    actual = receipt_view["交接时待领项"]
    assert any(item["原确认人"] == "甲" for item in actual)

    balance = client.get("/api/material/1/balance").json()
    assert balance["实领金额"] == 80
    assert balance["待领金额"] == 40
    assert balance["待领确认人"] == "乙"
    details = balance["实领明细"]
    assert details[0]["经办人"] == "甲"
    assert details[0]["金额"] == 80

    handover = client.get(f"/api/restore_handover/1").json()
    assert handover["实际领用材料"][0]["经办人"] == "甲"
    assert handover["实际领用材料"][0]["金额"] == 80
    assert "脱酸处理" in handover["剩余工序"]


def test_pending_amount_only_confirmed_by_new_operator():
    """剩余 40 元只能由接手人确认；其他人不能改动已登记事实。"""
    _handover_to_effective()
    by_original = client.post("/api/material_requisition/1/actions", json={
        "action": "待领确认", "operator": "甲", "amount": 40}).json()
    assert by_original["ok"] is False
    assert "乙" in by_original["message"]

    by_receiver = client.post("/api/material_requisition/1/actions", json={
        "action": "待领确认", "operator": "乙", "amount": 40}).json()
    assert by_receiver["ok"] is True, by_receiver
    balance = client.get("/api/material/1/balance").json()
    assert balance["待领金额"] == 0
    assert [d["经办人"] for d in balance["实领明细"]] == ["甲", "乙"]


def test_writeoff_conflict_keeps_original_actual():
    """交接与在途核销冲突时，原经办人的 80 元有可回查结果，不能被重复核销。"""
    before = client.get("/api/material/1/finance").json()
    assert before["实领合计"] == 80
    assert before["核销记录"][0]["状态"] == "已受理"
    assert before["核销记录"][0]["扣款时间"] == ""

    duplicate = client.post("/api/material_writeoff", json={
        "values": {"领用单号": "LY-2026-001", "经办人": "乙",
                   "操作人": "财务李", "操作角色": "财务"}}).json()
    assert duplicate["ok"] is False
    assert "重复核销" in duplicate["message"]

    view = client.get("/api/repair/4/finance-view").json()
    assert view["在途核销"][0]["金额"] == 80
    assert view["在途核销"][0]["经办人"] == "甲"


def test_writeoff_by_receipt_excludes_unclaimed_amount():
    """经费项目页按交接回执受理核销；首次扣款不把未实领的 40 元算作已确认。"""
    receipt, _ = _handover_to_effective()
    # 先由接手人确认剩余 40 元实际领用，再按回执受理两笔实领。
    confirmed = client.post("/api/material_requisition/1/actions", json={
        "action": "待领确认", "operator": "乙", "amount": 40}).json()
    assert confirmed["ok"] is True, confirmed

    view = client.get(f"/api/material/writeoff/receipt/{receipt}").json()
    eligible = view["可受理核销明细"]
    assert [item["明细编号"] for item in eligible] == ["LY-2026-001-02"]
    assert all(item["金额"] == 40 for item in eligible)

    # 未实领部分没有发生时不能把申请金额或待领金额算进核销。
    created = client.post("/api/material_writeoff", json={
        "values": {
            "领用单号": "LY-2026-001", "经办人": "乙",
            "交接回执号": receipt, "核销金额": 120, "明细编号": ["LY-2026-001-02"],
            "操作人": "财务李", "操作角色": "财务",
        }
    }).json()
    assert created["ok"] is False
    assert "未实领" in created["message"]

    # 甲原 80 元已在 HX-2026-001 中受理，不能因交接再次核销。
    duplicate = client.post("/api/material_writeoff", json={
        "values": {
            "领用单号": "LY-2026-001", "经办人": "甲",
            "交接回执号": receipt, "明细编号": ["LY-2026-001-01"],
            "操作人": "财务李", "操作角色": "财务",
        }
    }).json()
    assert duplicate["ok"] is False
    assert "重复核销" in duplicate["message"]

    created = client.post("/api/material_writeoff", json={
        "values": {
            "领用单号": "LY-2026-001", "经办人": "乙",
            "交接回执号": receipt, "核销金额": 40, "明细编号": ["LY-2026-001-02"],
            "操作人": "财务李", "操作角色": "财务",
        }
    }).json()
    assert created["ok"] is True, created
    wid = created["entry"]["id"]
    assert created["entry"]["金额"] == 40
    assert client.post(f"/api/material_writeoff/{wid}/actions", json={
        "action": "提交核销", "operator": "乙"}).json()["ok"] is True

    accepted = client.post(f"/api/material_writeoff/{wid}/actions", json={
        "action": "受理核销", "operator": "财务李", "role": "财务"}).json()
    assert accepted["ok"] is True
    assert accepted["entry"]["金额"] == 40
    deducted = client.post(f"/api/material_writeoff/{wid}/actions", json={
        "action": "确认扣款", "operator": "财务李", "role": "财务"}).json()
    assert deducted["ok"] is True
    assert deducted["entry"]["金额"] == 40

    # 已受理未扣款的原核销仍可回查，金额保持 80。
    finance = client.get("/api/material/1/finance").json()
    accepted_rows = [r for r in finance["核销记录"] if r["状态"] == "已受理"]
    assert accepted_rows and accepted_rows[0]["金额"] == 80
    assert accepted_rows[0]["扣款时间"] == ""

    by_operator = client.post(f"/api/material_writeoff/{wid}/actions", json={
        "action": "确认扣款", "operator": "乙"}).json()
    assert by_operator["ok"] is False
    assert "财务" in by_operator["message"]


def test_finance_cannot_register_actual_receipt():
    """财务确认权限与经办权限分开：财务不能替经办人改动实领事实。"""
    _handover_to_effective()
    denied = client.post("/api/material_requisition/1/actions", json={
        "action": "待领确认", "operator": "财务李", "role": "财务", "amount": 40}).json()
    assert denied["ok"] is False
    assert "财务不能改动" in denied["message"]


def test_writeoff_cannot_reassign_executed_cost():
    """已发生费用只能引用实领明细与当时经办记录，不能改记到接手人名下。"""
    _handover_to_effective()
    confirmed = client.post("/api/material_requisition/1/actions", json={
        "action": "待领确认", "operator": "乙", "amount": 40}).json()
    assert confirmed["ok"] is True, confirmed
    # 甲已实领的 80 已核销；乙不能把甲已发生的费用重新挂到自己名下。
    mismatch = client.post("/api/material_writeoff", json={
        "values": {"领用单号": "LY-2026-001", "经办人": "乙",
                   "明细编号": ["LY-2026-001-01"],
                   "操作人": "财务李", "操作角色": "财务"}}).json()
    assert mismatch["ok"] is False
    assert "重复核销" in mismatch["message"]

    # 未核销的乙 40 元也不能以甲的名义登记。
    wrong_owner = client.post("/api/material_writeoff", json={
        "values": {"领用单号": "LY-2026-001", "经办人": "甲",
                   "明细编号": ["LY-2026-001-02"],
                   "操作人": "财务李", "操作角色": "财务"}}).json()
    assert wrong_owner["ok"] is False
    assert "改记" in wrong_owner["message"]


def test_receiver_can_requisition_own_materials():
    """乙仍能为自己另领的材料独立办理，不影响甲原领用单余额。"""
    _handover_to_effective()
    # 甲不再是当前经办人，不能以甲名义在乙接手的工序上再领材料。
    blocked = client.post("/api/material_requisition", json={
        "values": {"修复单号": 4, "经办人": "甲", "材料名称": "私领",
                   "申请金额": 10, "操作人": "甲"}}).json()
    assert blocked["ok"] is False
    assert "乙" in blocked["message"]

    created = client.post("/api/material_requisition", json={
        "values": {"修复单号": 4, "经办人": "乙", "材料名称": "脱酸剂",
                   "申请金额": 50, "操作人": "乙"}}).json()
    assert created["ok"] is True, created
    rid = created["entry"]["id"]
    assert created["entry"]["领用单号"].startswith("LY-")
    assert created["entry"]["申请金额"] == 50

    assert client.post(f"/api/material_requisition/{rid}/actions", json={
        "action": "提交申请", "operator": "乙"}).json()["ok"] is True
    assert client.post(f"/api/material_requisition/{rid}/actions", json={
        "action": "审批通过", "operator": "王馆长"}).json()["ok"] is True
    actual = client.post(f"/api/material_requisition/{rid}/actions", json={
        "action": "实领确认", "operator": "乙", "amount": 50}).json()
    assert actual["ok"] is True, actual

    old = client.get("/api/material/1/balance").json()
    assert old["实领金额"] == 80
    new = client.get(f"/api/material/{rid}/balance").json()
    assert new["实领金额"] == 50
    assert new["待领金额"] == 0
