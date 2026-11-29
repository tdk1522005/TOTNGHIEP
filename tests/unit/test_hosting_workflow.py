"""Test 7 action hosting + 2 template (tuần 10 BƯỚC 2)."""
import json
import pytest

from src.models.v2 import TaskState, DomainEvent
from src.storage.sqlite_store import new_id
from src.seed_hosting import seed_hosting
from src.workflows.engine import OrchestrationEngine


@pytest.fixture
def hdb(db):
    """DB có seed hosting (migration 002 đã chạy trong db fixture)."""
    seed_hosting(db.store, now=db.clock.now())
    return db


def _receipt(store, case_id, action_type):
    row = store.connect().execute(
        "SELECT outputs FROM action_receipts WHERE case_id = ? AND action_type = ?"
        " AND status='succeeded' ORDER BY created_at DESC LIMIT 1",
        (case_id, action_type)).fetchone()
    return json.loads(row["outputs"]) if row else None


# ------------------------------------------------------------- H1: order
def test_H1_hosting_order_waits_payment_then_issues_site(hdb):
    case_id, _ = hdb.goals("KH-001", [
        {"intent": "order_purchase", "action": "purchase_hosting",
         "entities": {"order_type": "new", "plan_id": "HOST-PRO"}},
    ])
    hdb.engine.run_due(case_id)
    out = _receipt(hdb.store, case_id, "hosting.order.create")
    assert out is not None, "chưa tạo đơn hosting"
    order_id = out["order_id"]
    # chưa thanh toán -> site.issue phải CHỜ
    row = hdb.store.connect().execute(
        "SELECT state, wait_reason FROM tasks WHERE case_id=? AND handler='hosting.site.issue'",
        (case_id,)).fetchone()
    assert row["state"] == TaskState.WAITING.value
    assert row["wait_reason"] == "payment"
    # chưa thanh toán -> CHƯA có website
    assert hdb.store.connect().execute(
        "SELECT COUNT(*) n FROM site_instances WHERE contract_id=?", (order_id,)
    ).fetchone()["n"] == 0
    # thanh toán hợp lệ -> cấp website
    amount = hdb.store.get_order(order_id)["amount_vnd"]
    ev = DomainEvent(event_id=new_id("evt"), source="payment_simulator",
                     external_event_id="EXT-H1", type="payment.paid",
                     case_id=case_id, actor="payment_simulator",
                     occurred_at=hdb.clock.now(),
                     payload={"order_id": order_id, "amount_vnd": amount,
                              "currency": "VND", "transaction_id": "TXN-H1"})
    hdb.store.insert_event(ev)
    hdb.engine.resume_from_event(ev)
    hdb.engine.run_due(case_id)
    issue = _receipt(hdb.store, case_id, "hosting.site.issue")
    assert issue is not None and issue["instance_id"]
    row = hdb.store.connect().execute(
        "SELECT state FROM tasks WHERE case_id=? AND handler='hosting.site.issue'",
        (case_id,)).fetchone()
    assert row["state"] == TaskState.SUCCEEDED.value


# --------------------------------------------- H3: check -> restart -> SLA
def test_H3_site_check_diagnoses_quota_from_real_db(hdb):
    case_id, _ = hdb.goals("KH-002", [
        {"intent": "tech_support", "action": "hosting_support",
         "entities": {"instance_id": "INST-H2"}},
    ])
    hdb.engine.run_due(case_id)
    out = _receipt(hdb.store, case_id, "hosting.site.check")
    assert out["diagnosis"] == "QUOTA_EXCEEDED"


def test_H3_restart_waits_sla_then_settles(hdb):
    case_id, _ = hdb.goals("KH-001", [
        {"intent": "tech_support", "action": "hosting_restart",
         "entities": {"instance_id": "INST-H1"}},
    ])
    hdb.engine.run_due(case_id)
    row = hdb.store.connect().execute(
        "SELECT state, wait_reason, next_attempt_at FROM tasks"
        " WHERE case_id=? AND handler='hosting.service.restart'", (case_id,)).fetchone()
    # đã gửi lệnh restart -> task CHỜ (chưa báo thành công)
    assert row["state"] == TaskState.WAITING.value
    assert row["next_attempt_at"] is not None, "chờ SLA phải có mốc hẹn giờ"
    inst = hdb.store.connect().execute(
        "SELECT status FROM site_instances WHERE instance_id='INST-H1'").fetchone()
    assert inst["status"] == "restarting", "sau lệnh restart phải ở restarting"
    # chưa qua SLA -> settle không được
    from src.business.hosting import HostingService
    svc = HostingService(hdb.store, hdb.clock)
    s = svc.settle_restart("INST-H1")
    assert s["ok"] is False and s["error_code"] == "SLA_NOT_ELAPSED"
    # qua SLA -> task chạy lại và chốt
    hdb.clock.advance(6 * 60)
    hdb.engine.run_due(case_id)
    inst = hdb.store.connect().execute(
        "SELECT status FROM site_instances WHERE instance_id='INST-H1'").fetchone()
    assert inst["status"] == "active", "quá SLA phải chốt được"


def test_H3_restart_cooldown_is_terminal_not_retry(hdb):
    # INST-H7: restart gần nhất = 0 ngày trước -> cooldown 24h
    case_id, _ = hdb.goals("KH-001", [
        {"intent": "tech_support", "action": "hosting_restart",
         "entities": {"instance_id": "INST-H7"}},
    ])
    hdb.engine.run_due(case_id)
    row = hdb.store.connect().execute(
        "SELECT state, wait_detail FROM tasks WHERE case_id=?"
        " AND handler='hosting.service.restart'", (case_id,)).fetchone()
    assert row["state"] == TaskState.FAILED.value
    assert "COOLDOWN" in (row["wait_detail"] or "")


# ------------------------------------------ H4: backup + restore cần duyệt
def test_H4_restore_requires_approval_and_does_not_overwrite(hdb):
    case_id, _ = hdb.goals("KH-001", [
        {"intent": "tech_support", "action": "hosting_backup_restore",
         "entities": {"instance_id": "INST-H1"}},
    ])
    hdb.engine.run_due(case_id)
    row = hdb.store.connect().execute(
        "SELECT state, wait_reason FROM tasks WHERE case_id=?"
        " AND handler='hosting.backup.restore'", (case_id,)).fetchone()
    assert row["state"] == TaskState.WAITING.value
    assert row["wait_reason"] == "approval"
    # chưa duyệt -> dữ liệu KHÔNG bị ghi đè
    inst = hdb.store.connect().execute(
        "SELECT restored_at FROM site_instances WHERE instance_id='INST-H1'").fetchone()
    assert inst["restored_at"] is None, "chưa duyệt mà đã khôi phục!"


def test_H4_restore_after_approval_succeeds(hdb):
    case_id, _ = hdb.goals("KH-001", [
        {"intent": "tech_support", "action": "hosting_backup_restore",
         "entities": {"instance_id": "INST-H1"}},
    ])
    hdb.engine.run_due(case_id)
    appr = hdb.store.connect().execute(
        "SELECT approval_id, plan_revision, arguments_hash FROM approvals"
        " WHERE case_id=?", (case_id,)).fetchone()
    assert appr is not None, "phải tạo approval"
    # duyệt
    hdb.store.decide_approval(appr["approval_id"], "approved", "nv-a")
    ev = DomainEvent(event_id=new_id("evt"), source="approver",
                     external_event_id="EXT-APR", type="approval.decided",
                     case_id=case_id, actor="nv-a", occurred_at=hdb.clock.now(),
                     payload={"approval_id": appr["approval_id"],
                              "decision": "approved"})
    hdb.store.insert_event(ev)
    hdb.engine.resume_from_event(ev)
    hdb.engine.run_due(case_id)
    out = _receipt(hdb.store, case_id, "hosting.backup.restore")
    assert out is not None, "sau duyệt phải khôi phục được"
    inst = hdb.store.connect().execute(
        "SELECT restored_at FROM site_instances WHERE instance_id='INST-H1'").fetchone()
    assert inst["restored_at"] is not None


def test_H4_approval_hash_mismatch_is_not_reused(hdb):
    """Approval duyệt cho (inst,backup) khác -> KHÔNG được dùng lại."""
    case_id, _ = hdb.goals("KH-001", [
        {"intent": "tech_support", "action": "hosting_backup_restore",
         "entities": {"instance_id": "INST-H1"}},
    ])
    hdb.engine.run_due(case_id)
    appr = hdb.store.connect().execute(
        "SELECT approval_id, arguments_hash FROM approvals WHERE case_id=?",
        (case_id,)).fetchone()
    hdb.store.decide_approval(appr["approval_id"], "approved", "nv-a")
    # đổi arguments_hash -> approval cũ không hợp lệ
    hdb.store.connect().execute(
        "UPDATE approvals SET arguments_hash='deadbeef' WHERE approval_id=?",
        (appr["approval_id"],))
    ev = DomainEvent(event_id=new_id("evt"), source="approver",
                     external_event_id="EXT-APR2", type="approval.decided",
                     case_id=case_id, actor="nv-a", occurred_at=hdb.clock.now(),
                     payload={"approval_id": appr["approval_id"],
                              "decision": "approved"})
    hdb.store.insert_event(ev)
    hdb.engine.resume_from_event(ev)
    hdb.engine.run_due(case_id)
    out = _receipt(hdb.store, case_id, "hosting.backup.restore")
    assert out is None, "approval sai hash KHÔNG được dùng để khôi phục"


# ------------------------------------------------- plan lookup + nâng gói
def test_plan_lookup_returns_db_prices(hdb):
    case_id, _ = hdb.goals("KH-001", [
        {"intent": "order_purchase", "action": "hosting_inquiry",
         "entities": {"plan_id": "HOST-BUSINESS"}},
    ])
    hdb.engine.run_due(case_id)
    out = _receipt(hdb.store, case_id, "hosting.plan.lookup")
    assert out["plan"]["price_vnd"] == 1_200_000


def test_quota_branch_creates_upgrade_order(hdb):
    case_id, _ = hdb.goals("KH-002", [
        {"intent": "tech_support", "action": "hosting_support",
         "entities": {"instance_id": "INST-H2", "order_type": "upgrade",
                      "plan_id": "HOST-PRO", "from_plan_id": "HOST-BASIC"},
         "conditions": ["diagnosis_is=QUOTA_EXCEEDED"]},
    ])
    hdb.engine.run_due(case_id)
    out = _receipt(hdb.store, case_id, "hosting.order.create")
    assert out is not None, "QUOTA_EXCEEDED phải sinh nhánh nâng gói"
    assert out["amount_vnd"] == 300_000  # PRO - BASIC


def test_quota_branch_does_not_fire_for_other_diagnosis(hdb):
    """ALREADY_ACTIVE -> KHÔNG được tạo đơn nâng gói."""
    case_id, _ = hdb.goals("KH-001", [
        {"intent": "tech_support", "action": "hosting_support",
         "entities": {"instance_id": "INST-H1", "order_type": "upgrade",
                      "plan_id": "HOST-PRO", "from_plan_id": "HOST-BASIC"},
         "conditions": ["diagnosis_is=QUOTA_EXCEEDED"]},
    ])
    hdb.engine.run_due(case_id)
    out = _receipt(hdb.store, case_id, "hosting.order.create")
    assert out is None, "không được nâng gói khi chẩn đoán không phải QUOTA"


def test_pdfdesk_action_is_gone_but_hosting_still_works(hdb):
    """Phương án B (06/11): lớp PDFDesk đã VÔ HIỆU hoàn toàn.

    - Allowlist 8 action hosting (không còn 'order.create' cũ).
    - Goal trỏ 'PDF-BASIC' (gói không tồn tại) vẫn đi workflow hosting, nhưng
      handler plan.lookup phải trả PLAN_NOT_FOUND - KHÔNG crash, KHÔNG tạo đơn.
    """
    from src.workflows.actions import ActionRegistry
    allow = set(ActionRegistry()._actions.keys())
    assert "order.create" not in allow
    assert "license.issue" not in allow
    assert "device.transfer" not in allow
    assert allow == {
        "hosting.plan.lookup", "hosting.site.check", "hosting.service.restart",
        "hosting.backup.take", "hosting.backup.select", "hosting.backup.restore",
        "hosting.order.create", "hosting.site.issue",
        # Orchestration V2: hậu kiểm (chỉ chạy khi bật V2, nhưng vẫn thuộc allowlist)
        "hosting.postcondition.verify",
        # (17/11) tài khoản quản trị: đổi mật khẩu + hậu kiểm
        "hosting.account.change_password", "hosting.account.verify",
    }

    case_id, _ = hdb.goals("KH-001", [
        {"intent": "order_purchase", "action": "purchase",
         "entities": {"order_type": "new", "plan_id": "PDF-BASIC"}},
    ])
    hdb.engine.run_due(case_id)
    tasks = {r["handler"]: r["state"] for r in hdb.store.get_tasks(case_id)}
    # Workflow hosting vẫn chạy (không crash vì gói lạ): plan.lookup fail
    # -> hosting.order.create bị reject, KHÔNG tạo đơn sai giá.
    assert tasks.get("hosting.plan.lookup") == "failed"
    assert tasks.get("hosting.order.create") in ("rejected", "skipped", "failed")
    n_orders = hdb.store.connect().execute(
        "SELECT COUNT(*) n FROM orders").fetchone()["n"]
    assert n_orders == 0
