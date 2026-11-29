"""
Unit test lớp hosting (tuần 10, H1-H4).

Kiểm chứng bằng HẬU ĐIỀU KIỆN thật trong DB, không đọc lời LLM.
Không cần Ollama/Gmail/Jev - chạy offline hoàn toàn.
"""

from datetime import timedelta

import pytest

from src.business.hosting import HostingService
from src.business.hosting_policy import (
    SiteDiagnosis,
    needs_approval_for_payment_change,
    needs_approval_for_plan,
    needs_approval_for_renew,
    needs_approval_for_upgrade,
)


@pytest.fixture
def host(tmp_path):
    from src.clock import Clock
    from src.seed_hosting import seed_hosting
    from src.storage.sqlite_store import SQLiteStore
    clock = Clock(mode="fixed", fixed_now="2026-11-05T00:00:00Z")
    store = SQLiteStore(tmp_path / "hosting.db", clock)
    store.migrate()
    seed_hosting(store, now=clock.now())
    svc = HostingService(store, clock)
    yield svc, store, clock
    store.close()


# ------------------------------------------------------------------ chẩn đoán
def test_seed_creates_instances(host):
    svc, store, clock = host
    assert len(svc.list_plans()) == 4
    assert len(svc.list_instances("KH-001")) == 2
    row = store.connect().execute(
        "SELECT COUNT(*) n FROM site_instances").fetchone()["n"]
    assert row == 7


def test_diagnose_reads_real_state_not_guessed(host):
    """Mỗi mã chẩn đoán đến từ trạng thái THẬT trong DB, không phải đoán."""
    svc, store, clock = host
    assert svc.diagnose("INST-H1")["diagnosis"] == SiteDiagnosis.ALREADY_ACTIVE.value
    assert svc.diagnose("INST-H2")["diagnosis"] == SiteDiagnosis.QUOTA_EXCEEDED.value
    assert svc.diagnose("INST-H3")["diagnosis"] == SiteDiagnosis.SSL_EXPIRED.value
    assert svc.diagnose("INST-H4")["diagnosis"] == SiteDiagnosis.IN_RESTART_WINDOW.value
    assert svc.diagnose("INST-H5")["diagnosis"] == SiteDiagnosis.DOWN_AFTER_RESTART.value
    assert svc.diagnose("INST-H6")["diagnosis"] == SiteDiagnosis.EXPIRED.value
    assert svc.diagnose("INST-NOPE")["diagnosis"] == SiteDiagnosis.UNKNOWN_CONTRACT.value


def test_inspect_does_not_leak_other_customer(host):
    svc, store, clock = host
    r = svc.inspect_instance("INST-H1", requesting_customer_id="KH-999")
    assert r["ok"] is False
    assert r["error_code"] == "INSTANCE_NOT_OWNED_BY_CUSTOMER"


# ------------------------------------------------------------------ H3 restart
def test_restart_has_sla_delay_then_settles(host):
    """Restart không 'tức thì' thành công - phải qua SLA rồi mới active."""
    svc, store, clock = host
    r = svc.restart("INST-H1", "KH-001")
    assert r["ok"] is True
    assert r["status"] == "restarting"
    assert svc.get_instance("INST-H1")["status"] == "restarting"

    # Chưa qua SLA -> settle phải báo lỗi (nguyên tắc: chưa biết != sai)
    s = svc.settle_restart("INST-H1")
    assert s["ok"] is False and s["error_code"] == "SLA_NOT_ELAPSED"

    # Qua SLA -> chốt thành công
    clock.advance(6 * 60)
    s = svc.settle_restart("INST-H1", succeeded=True)
    assert s["ok"] is True and s["status"] == "active"
    assert svc.get_instance("INST-H1")["status"] == "active"


def test_restart_failure_leaves_down(host):
    """Restart xong mà website vẫn down -> DOWN, không giả vờ thành công."""
    svc, store, clock = host
    svc.restart("INST-H1", "KH-001")
    clock.advance(6 * 60)
    s = svc.settle_restart("INST-H1", succeeded=False)
    assert s["status"] == "down"


def test_restart_cooldown_24h(host):
    """Giới hạn thao tác: restart tối đa 1 lần / 24h."""
    svc, store, clock = host
    assert svc.restart("INST-H1", "KH-001")["ok"] is True
    clock.advance(6 * 60)
    svc.settle_restart("INST-H1")
    r = svc.restart("INST-H1", "KH-001")
    assert r["ok"] is False
    assert r["error_code"] == "RESTART_COOLDOWN_ACTIVE"


def test_restart_rejects_wrong_owner(host):
    svc, store, clock = host
    r = svc.restart("INST-H1", "KH-002")
    assert r["ok"] is False and r["error_code"] == "INSTANCE_WRONG_OWNER"


# ------------------------------------------------------------------ H4 backup
def test_backup_take_and_restore_requires_approval(host):
    """Hành động phá hủy (ghi đè dữ liệu đang chạy) -> LUÔN cần duyệt."""
    svc, store, clock = host
    b = svc.take_backup("INST-H1", "KH-001")
    assert b["ok"] is True
    r = svc.restore("INST-H1", b["backup_id"], "KH-001")
    assert r["ok"] is False
    assert r["error_code"] == "APPROVAL_REQUIRED"
    assert r["requires_approval"] is True


def test_restore_with_approval_succeeds(host):
    svc, store, clock = host
    b = svc.take_backup("INST-H1", "KH-001")
    r = svc.restore("INST-H1", b["backup_id"], "KH-001", approval_id="apv_test")
    assert r["ok"] is True
    assert svc.get_instance("INST-H1")["restored_at"] is not None


def test_backup_retention_keeps_7(host):
    svc, store, clock = host
    for _ in range(9):
        clock.advance(25 * 3600)
        svc.take_backup("INST-H1", "KH-001")
    n = store.connect().execute(
        "SELECT COUNT(*) n FROM backups WHERE instance_id='INST-H1'").fetchone()["n"]
    assert n == 7


# ------------------------------------------------------------------ H1 order
def test_order_created_awaiting_payment(host):
    svc, store, clock = host
    oid = svc.create_order("case_x", "KH-001", "HOST-PRO", "new", 450_000)
    assert oid is not None
    row = store.connect().execute(
        "SELECT status FROM orders WHERE order_id=?", (oid,)).fetchone()
    assert row["status"] == "awaiting_payment"


def test_order_rejects_wrong_price(host):
    """Giá do LLM bịa (không khớp catalog) -> không tạo được đơn."""
    svc, store, clock = host
    assert svc.create_order("c", "KH-001", "HOST-PRO", "new", 999) is None


def test_order_idempotent(host):
    svc, store, clock = host
    a = svc.create_order("c", "KH-001", "HOST-PRO", "new", 450_000)
    b = svc.create_order("c", "KH-001", "HOST-PRO", "new", 450_000)
    assert a == b


def test_issue_instance_after_paid(host):
    """H1: thanh toán hợp lệ -> cấp đúng 1 website, đúng chủ, idempotent."""
    svc, store, clock = host
    oid = svc.create_order("c", "KH-002", "HOST-PRO", "new", 450_000)
    res = svc.register_payment(
        oid, 450_000, "VND", "TXN-1", clock.now())
    assert res["ok"] is True
    r = svc.issue_instance(oid, "KH-002")
    assert r["ok"] is True
    n = store.connect().execute(
        "SELECT COUNT(*) n FROM site_instances WHERE contract_id=?", (oid,)
    ).fetchone()["n"]
    assert n == 1
    # Cấp lần 2 -> idempotent, không tạo website thứ 2
    r2 = svc.issue_instance(oid, "KH-002")
    assert r2["ok"] is True and "duplicate" in (r2.get("note") or "")
    n2 = store.connect().execute(
        "SELECT COUNT(*) n FROM site_instances WHERE contract_id=?", (oid,)
    ).fetchone()["n"]
    assert n2 == 1


# ------------------------------------------------------------------ ngưỡng duyệt
def test_five_approval_thresholds():
    """5 ngưỡng phải người duyệt - mỗi ngưỡng 1 hằng số, test được."""
    assert needs_approval_for_plan("HOST-VPS", 1) is True
    assert needs_approval_for_plan("HOST-BASIC", 12) is True
    assert needs_approval_for_plan("HOST-BASIC", 11) is False
    assert needs_approval_for_upgrade(2_000_001) is True
    assert needs_approval_for_upgrade(2_000_000) is False
    assert needs_approval_for_renew(24) is True
    assert needs_approval_for_renew(23) is False
    assert needs_approval_for_payment_change(30) is True
    assert needs_approval_for_payment_change(29) is False


def test_approval_reason_maps_each_operation(host):
    svc, store, clock = host
    assert svc.approval_reason(operation="restore") == "RESTORE_DESTRUCTIVE"
    assert svc.approval_reason(plan_id="HOST-VPS") == "PLAN_VPS_OR_LONG_TERM"
    assert svc.approval_reason(upgrade_diff_vnd=3_000_000) == \
        "UPGRADE_DIFF_ABOVE_THRESHOLD"
    assert svc.approval_reason(renew_months=36) == "RENEW_ABOVE_24_MONTHS"
    assert svc.approval_reason(days_before_expiry=45) == \
        "PAYMENT_CHANGE_WITHIN_WINDOW"
    assert svc.approval_reason(plan_id="HOST-BASIC", term_months=1) is None


# ------------------------------------------------------------------ giá
def test_plan_prices_match_policy(host):
    svc, store, clock = host
    prices = {p["plan_id"]: p["price_vnd"] for p in svc.list_plans()}
    assert prices == {"HOST-BASIC": 150_000, "HOST-PRO": 450_000,
                      "HOST-BUSINESS": 1_200_000, "HOST-VPS": 3_500_000}


def test_upgrade_fee_is_price_difference(host):
    """Phí nâng gói = chênh lệch giá/tháng (không tính % ngày còn lại)."""
    svc, store, clock = host
    q = svc.quote_upgrade("HOST-BASIC", "HOST-PRO")
    assert q["amount_vnd"] == 300_000
    assert svc.quote_upgrade("HOST-PRO", "HOST-BASIC") is None