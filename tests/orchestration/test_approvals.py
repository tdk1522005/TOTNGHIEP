"""
Test 5 ngưỡng phải người duyệt (lớp hosting) — nối TỪ POLICY VÀO ENGINE.

Mục tiêu: chứng minh rằng ngưỡng duyệt KHÔNG chỉ nằm trong hàm policy mà
đã chạy THẬT trong engine:
  - vượt ngưỡng        -> task WAITING(approval), CHƯA tạo đơn, CHƯA ghi đè
  - duyệt xong         -> task chạy lại, hành động mới được thực hiện
  - approval sai thông số -> KHÔNG dùng được (2 con dấu: revision + args hash)
  - dưới ngưỡng        -> KHÔNG cần duyệt, chạy thẳng

5 ngưỡng (hosting_policy.py):
  (1) gói VPS hoặc hợp đồng >= 12 tháng  -> PLAN_VPS_OR_LONG_TERM
  (2) nâng gói chênh > 2tr/tháng          -> UPGRADE_DIFF_ABOVE_THRESHOLD
  (3) gia hạn >= 24 tháng                -> RENEW_ABOVE_24_MONTHS
  (4) khôi phục dữ liệu ghi đè           -> RESTORE_DESTRUCTIVE
  (5) đổi phương thức thanh toán >=30 ngày-> PAYMENT_CHANGE_WITHIN_WINDOW
"""

import json

import pytest

from src.models.v2 import DomainEvent
from src.storage.sqlite_store import new_id


def _task(conn, case_id, handler):
    return conn.execute(
        "SELECT state, wait_reason, wait_detail FROM tasks WHERE case_id = ?"
        " AND handler = ? ORDER BY created_at LIMIT 1", (case_id, handler)
    ).fetchone()


def _approve(db, case_id, approval_id, actor="nv-binh"):
    """Nhân viên duyệt + event approval.decided -> task chờ approval chạy lại."""
    db.store.decide_approval(approval_id, "approved", actor)
    ev = DomainEvent(event_id=new_id("evt"), source="approver",
                     external_event_id=new_id("ext"), type="approval.decided",
                     case_id=case_id, actor=actor, occurred_at=db.clock.now(),
                     payload={"approval_id": approval_id, "decision": "approved"})
    db.store.insert_event(ev)
    db.engine.resume_from_event(ev)
    db.engine.run_due(case_id)


def _approvals(db, case_id):
    return db.store.connect().execute(
        "SELECT approval_id, decision, arguments_hash FROM approvals"
        " WHERE case_id = ? ORDER BY created_at", (case_id,)).fetchall()


# ============================================================ NGƯỠNG (1)
def test_threshold1_vps_plan_waits_for_approval(db):
    """(1) Gói VPS -> phải có người duyệt, KHÔNG tạo đơn trước."""
    case_id, [g] = db.goals("KH-001", [
        {"intent": "order_purchase", "action": "purchase",
         "entities": {"order_type": "new", "plan_id": "HOST-VPS"}}])
    db.engine.run_due(case_id)
    row = _task(db.store.connect(), case_id, "hosting.order.create")
    assert row["state"] == "waiting"
    assert row["wait_reason"] == "approval"
    assert "PLAN_VPS_OR_LONG_TERM" in (row["wait_detail"] or "")
    # CHƯA tạo đơn
    n = db.store.connect().execute(
        "SELECT COUNT(*) n FROM orders WHERE customer_id='KH-001'"
        " AND product_id='HOST-VPS'").fetchone()["n"]
    assert n == 0, "vượt ngưỡng duyệt thì CHƯA được tạo đơn"
    # có 1 approval đang chờ
    aps = _approvals(db, case_id)
    assert len(aps) == 1 and aps[0]["decision"] is None


def test_threshold1_approved_then_order_created(db):
    """(1) Duyệt xong -> đơn VPS được tạo."""
    case_id, [g] = db.goals("KH-001", [
        {"intent": "order_purchase", "action": "purchase",
         "entities": {"order_type": "new", "plan_id": "HOST-VPS"}}])
    db.engine.run_due(case_id)
    aps = _approvals(db, case_id)
    _approve(db, case_id, aps[0]["approval_id"])
    row = _task(db.store.connect(), case_id, "hosting.order.create")
    assert row["state"] == "succeeded"
    n = db.store.connect().execute(
        "SELECT COUNT(*) n FROM orders WHERE customer_id='KH-001'"
        " AND product_id='HOST-VPS' AND status='awaiting_payment'"
    ).fetchone()["n"]
    assert n == 1, "sau duyệt thì đơn mới được tạo"


def test_threshold1_below_threshold_no_approval_needed(db):
    """Dưới ngưỡng (gói Pro 1 tháng) -> KHÔNG cần duyệt, chạy thẳng."""
    case_id, [g] = db.goals("KH-001", [
        {"intent": "order_purchase", "action": "purchase",
         "entities": {"order_type": "new", "plan_id": "HOST-PRO",
                      "term_months": 1}}])
    db.engine.run_due(case_id)
    row = _task(db.store.connect(), case_id, "hosting.order.create")
    assert row["state"] == "succeeded"
    assert len(_approvals(db, case_id)) == 0


def test_threshold1_long_term_12_months_waits(db):
    """(1) Hợp đồng >= 12 tháng (dù gói Basic) -> cũng phải duyệt."""
    case_id, [g] = db.goals("KH-001", [
        {"intent": "order_purchase", "action": "purchase",
         "entities": {"order_type": "new", "plan_id": "HOST-BASIC",
                      "term_months": 12}}])
    db.engine.run_due(case_id)
    row = _task(db.store.connect(), case_id, "hosting.order.create")
    assert row["state"] == "waiting" and row["wait_reason"] == "approval"


# ============================================================ NGƯỠNG (2)
def test_threshold2_upgrade_diff_above_2tr_waits(db):
    """(2) Nâng gói chênh > 2tr/tháng -> phải duyệt.

    HOST-BASIC (150k) -> HOST-VPS (3.5tr) = chênh 3.35tr > 2tr.

    GHI CHÚ THẬT: với 4 gói đã chốt (150k / 450k / 1.2tr / 3.5tr-VPS), cặp
    DUY NHẤT chênh > 2tr chính là nâng lên gói VPS. Nên thao tác này vượt CẢ
    ngưỡng (1) lẫn ngưỡng (2); policy trả về mã ưu tiên (1). Test chấp nhận
    cả hai mã vì đều đúng, và test tầng policy (test_hosting.py) đã chứng minh
    riêng ngưỡng (2) với diff 2.000.001.
    """
    # INST-H2 (KH-002) có quota 100% -> QUOTA_EXCEEDED -> nhánh nâng gói chạy
    case_id, [g] = db.goals("KH-002", [
        {"intent": "tech_support", "action": "hosting_support",
         "entities": {"instance_id": "INST-H2", "order_type": "upgrade",
                      "plan_id": "HOST-VPS", "from_plan_id": "HOST-BASIC"},
         "conditions": ["diagnosis_is=QUOTA_EXCEEDED"]}])
    db.engine.run_due(case_id)
    row = _task(db.store.connect(), case_id, "hosting.order.create")
    assert row["state"] == "waiting" and row["wait_reason"] == "approval"
    assert ("UPGRADE_DIFF_ABOVE_THRESHOLD" in (row["wait_detail"] or "")
            or "PLAN_VPS_OR_LONG_TERM" in (row["wait_detail"] or ""))


def test_threshold2_upgrade_diff_below_threshold_no_approval(db):
    """Nâng gói chênh <= 2tr -> KHÔNG cần duyệt."""
    # INST-H2 đang HOST-BASIC; nâng lên HOST-PRO = chênh 300k < 2tr
    case_id, [g] = db.goals("KH-002", [
        {"intent": "tech_support", "action": "hosting_support",
         "entities": {"instance_id": "INST-H2", "order_type": "upgrade",
                      "plan_id": "HOST-PRO", "from_plan_id": "HOST-BASIC"},
         "conditions": ["diagnosis_is=QUOTA_EXCEEDED"]}])
    db.engine.run_due(case_id)
    row = _task(db.store.connect(), case_id, "hosting.order.create")
    assert row["state"] == "succeeded"
    assert len(_approvals(db, case_id)) == 0


# ============================================================ NGƯỠNG (3)
def test_threshold3_renew_24_months_waits(db):
    """(3) Gia hạn >= 24 tháng -> phải duyệt."""
    case_id, [g] = db.goals("KH-001", [
        {"intent": "order_purchase", "action": "purchase",
         "entities": {"order_type": "renew", "plan_id": "HOST-PRO",
                      "renew_months": 24}}])
    db.engine.run_due(case_id)
    row = _task(db.store.connect(), case_id, "hosting.order.create")
    assert row["state"] == "waiting" and row["wait_reason"] == "approval"
    assert "RENEW_ABOVE_24_MONTHS" in (row["wait_detail"] or "")


def test_threshold3_renew_23_months_no_approval(db):
    """Gia hạn 23 tháng -> dưới ngưỡng -> không duyệt."""
    case_id, [g] = db.goals("KH-001", [
        {"intent": "order_purchase", "action": "purchase",
         "entities": {"order_type": "renew", "plan_id": "HOST-PRO",
                      "renew_months": 23}}])
    db.engine.run_due(case_id)
    row = _task(db.store.connect(), case_id, "hosting.order.create")
    assert row["state"] == "succeeded"
    assert len(_approvals(db, case_id)) == 0


# ============================================================ NGƯỠNG (4)
def test_threshold4_restore_always_waits(db):
    """(4) Khôi phục dữ liệu -> LUÔN chờ duyệt, dữ liệu chưa bị ghi đè."""
    case_id, [g] = db.goals("KH-001", [
        {"intent": "tech_support", "action": "hosting_backup_restore",
         "entities": {"instance_id": "INST-H1"}}])
    db.engine.run_due(case_id)
    row = _task(db.store.connect(), case_id, "hosting.backup.restore")
    assert row["state"] == "waiting" and row["wait_reason"] == "approval"
    inst = db.store.connect().execute(
        "SELECT restored_at FROM site_instances WHERE instance_id='INST-H1'"
    ).fetchone()
    assert inst["restored_at"] is None, "chưa duyệt thì KHÔNG ghi đè dữ liệu"


# ============================================================ NGƯỠNG (5)
def test_threshold5_payment_change_30_days_waits(db):
    """(5) Đổi phương thức thanh toán khi còn >= 30 ngày -> phải duyệt."""
    case_id, [g] = db.goals("KH-001", [
        {"intent": "order_purchase", "action": "purchase",
         "entities": {"order_type": "payment_change", "plan_id": "HOST-PRO",
                      "days_before_expiry": 45}}])
    db.engine.run_due(case_id)
    row = _task(db.store.connect(), case_id, "hosting.order.create")
    assert row["state"] == "waiting" and row["wait_reason"] == "approval"
    assert "PAYMENT_CHANGE_WITHIN_WINDOW" in (row["wait_detail"] or "")


def test_threshold5_payment_change_29_days_no_approval(db):
    """Đổi phương thức thanh toán khi còn 29 ngày -> dưới ngưỡng."""
    case_id, [g] = db.goals("KH-001", [
        {"intent": "order_purchase", "action": "purchase",
         "entities": {"order_type": "payment_change", "plan_id": "HOST-PRO",
                      "days_before_expiry": 29}}])
    db.engine.run_due(case_id)
    row = _task(db.store.connect(), case_id, "hosting.order.create")
    assert row["state"] == "succeeded"
    assert len(_approvals(db, case_id)) == 0


# ==================================================== 2 CON DẤU CỦA APPROVAL
def test_approval_with_wrong_arguments_is_not_reused(db):
    """Approval duyệt cho thông số KHÁC -> KHÔNG dùng được.

    2 con dấu: plan_revision + arguments_hash. Đổi thông số giữa lúc chờ và
    lúc duyệt -> hash khác -> approval cũ KHÔNG áp dụng.
    """
    case_id, [g] = db.goals("KH-001", [
        {"intent": "order_purchase", "action": "purchase",
         "entities": {"order_type": "new", "plan_id": "HOST-VPS"}}])
    db.engine.run_due(case_id)
    aps = _approvals(db, case_id)
    assert len(aps) == 1
    old_hash = aps[0]["arguments_hash"]

    # Duyệt approval này, NHƯNG đổi thông số goal sang gói khác trước khi
    # chạy lại -> hash phải khác -> approval cũ không dùng được.
    db.store.decide_approval(aps[0]["approval_id"], "approved", "nv-binh")
    # Đổi gói nhưng GIỮ term_months=12 -> vẫn vượt ngưỡng, nhưng thông số
    # (gói) khác -> arguments_hash khác -> approval cũ KHÔNG dùng được.
    db.store.connect().execute(
        "UPDATE goals SET entities = ? WHERE goal_id = ?",
        (json.dumps({"order_type": "new", "plan_id": "HOST-BUSINESS",
                     "term_months": 12}), g))
    ev = DomainEvent(event_id=new_id("evt"), source="approver",
                     external_event_id=new_id("ext"), type="approval.decided",
                     case_id=case_id, actor="nv-binh", occurred_at=db.clock.now(),
                     payload={"approval_id": aps[0]["approval_id"],
                              "decision": "approved"})
    db.store.insert_event(ev)
    db.engine.resume_from_event(ev)
    db.engine.run_due(case_id)

    conn = db.store.connect()
    # Approval cũ vẫn là của HOST-VPS; đơn phải là của HOST-BUSINESS
    # (tức là KHÔNG dùng lại approval cũ -> phải tạo approval mới, chờ lại).
    row = _task(conn, case_id, "hosting.order.create")
    assert row["state"] == "waiting", "approval cũ KHÔNG được dùng cho thông số mới"
    n_orders = conn.execute(
        "SELECT COUNT(*) n FROM orders WHERE customer_id='KH-001'"
        " AND product_id='HOST-BUSINESS'").fetchone()["n"]
    assert n_orders == 0, "chưa có approval đúng thông số thì chưa tạo đơn"
    aps2 = _approvals(db, case_id)
    assert len(aps2) == 2, "phải tạo approval MỚI cho thông số mới"
    assert aps2[1]["arguments_hash"] != old_hash
