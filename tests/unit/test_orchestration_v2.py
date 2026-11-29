"""Orchestration V2: hậu kiểm (postcondition) + escalation trace.

V2 được bật bằng settings.orchestration_v2 = True (opt-in; test V1 giữ V1).
Điểm mấu chốt (mục 2 PROJECT_STATE): "approved" != "completed" - chỉ khi có
hậu điều kiện (verify) mới báo thành công; thất bại -> escalation có trace.
"""
import json

from src.business.hosting import HostingService
from src.models.v2 import TaskState
from src.seed_hosting import seed_hosting
from src.workflows.actions import HandlerContext


def _v2_db(db):
    """DB có seed hosting + V2 BẬT."""
    seed_hosting(db.store, now=db.clock.now())
    db.settings.orchestration_v2 = True
    return db


def test_v2_restart_adds_verify_and_reports_postcondition(db):
    """check -> restart -> chờ SLA -> check lại -> VERIFY: verdict SUCCESS
    (bằng chứng hậu điều kiện, không phải restart receipt)."""
    _v2_db(db)
    case_id, _ = db.goals("KH-001", [
        {"intent": "tech_support", "action": "hosting_restart",
         "entities": {"instance_id": "INST-H1"}},
    ])
    handlers = [r["handler"] for r in db.store.get_tasks(case_id)]
    # (19/11) KHONG assert handlers[-1]: get_tasks ORDER BY created_at,
    # task_id voi clock dinh (created_at trung) + task_id random -> thu
    # ngu tu nhien. Assert DETERMINISTIC: task hieu kiem PHAI ton tai.
    assert "hosting.postcondition.verify" in handlers, (
        "V2 phải thêm task hậu kiểm cuối chuỗi")
    db.engine.run_due(case_id)
    # restart vẫn CHỜ SLA (nhánh chờ thật, không bịa "đã khôi phục")
    row = db.store.connect().execute(
        "SELECT state FROM tasks WHERE case_id=? AND handler='hosting.service.restart'",
        (case_id,)).fetchone()
    assert row["state"] == TaskState.WAITING.value
    db.clock.advance(6 * 60)
    db.engine.run_due(case_id)
    out = db.store.connect().execute(
        "SELECT outputs FROM action_receipts WHERE case_id=?"
        " AND action_type='hosting.postcondition.verify'"
        " AND status='succeeded'", (case_id,)).fetchone()
    assert out is not None, "V2 phải có receipt hậu kiểm"
    data = json.loads(out["outputs"])
    assert data["verdict"] == "SUCCESS"
    assert data["observed_status"] == "active"
    # không có escalation khi hậu điều kiện đạt
    assert db.store.open_escalations(case_id) == []


def test_v2_failed_postcondition_opens_escalation_with_trace(db):
    """INST-H5 (DOWN_AFTER_RESTART): hậu kiểm đọc THẬT trạng thái -> verdict
    FAILED -> escalation có lý do + trace receipts (không 'im lặng' thất bại)."""
    _v2_db(db)
    assert HostingService(db.store, db.clock).take_backup("INST-H5", "KH-005")["ok"]
    case_id, _ = db.goals("KH-005", [
        {"intent": "tech_support", "action": "hosting_backup_restore",
         "entities": {"instance_id": "INST-H5"}},
    ])
    db.engine.run_due(case_id)
    # restore vẫn chờ approval (bất biến: chưa duyệt = 0 mutation)
    rrow = db.store.connect().execute(
        "SELECT state, wait_reason FROM tasks WHERE case_id=?"
        " AND handler='hosting.backup.restore'", (case_id,)).fetchone()
    assert rrow["state"] == TaskState.WAITING.value
    assert rrow["wait_reason"] == "approval"
    # Chạy thẳng handler verify trên instance DOWN (tương đương khi task chạy
    # đến lượt): phải ghi verdict FAILED + escalation.
    task_row = db.store.connect().execute(
        "SELECT * FROM tasks WHERE case_id=?"
        " AND handler='hosting.postcondition.verify'", (case_id,)
    ).fetchone()
    task = db.store.task_to_model(task_row)
    goal_stub = type("G", (), {"goal_id": task.goal_id,
                                "entities": {"instance_id": "INST-H5"}})()
    ctx = HandlerContext(store=db.store, clock=db.clock, case_id=case_id,
                         customer_id="KH-005", actor=None, goal=goal_stub,
                         results={}, now=db.clock.now(),
                         hosting_svc=HostingService(db.store, db.clock))
    from src.workflows.actions import ActionRegistry
    res = ActionRegistry().get("hosting.postcondition.verify").handler(ctx, task)
    assert res.status == "terminal_failed"
    assert res.result["verdict"] == "FAILED"
    assert res.result["observed_status"] == "down"
    esc = db.store.open_escalations(case_id)
    assert len(esc) == 1
    assert esc[0]["reason_code"] == "POSTCONDITION_FAILED"
    # trace: site.check, backup.select, and failed verification
    refs = json.loads(esc[0]["trace_refs"])
    assert len(refs) >= 2, "escalation phải có trace, không để trống"
