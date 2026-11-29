"""
Unit test business (không cần LLM/mạng) - LỚP HOSTING.

PHƯƠNG ÁN B (06/11): viết lại cho lớp hosting. GIỮ NGUYÊN TÊN TEST (mã A02,
A03, A05, A13, A30) vì luận văn + slide đã trích dẫn. Đổi nội dung:
license/device -> website/instance; catalog PDFDesk -> hosting_plans.

Áp dụng acceptance case A02/A03/A05/A13/A30 (những cái thuộc phạm vi business
service) và kiểm tra hậu điều kiện thật trong DB.
"""

from datetime import timedelta

from src.business.hosting import HostingService
from src.business.hosting_policy import SiteDiagnosis
from src.business.policy import condition_quoted_price_lte


def _svc(db):
    return HostingService(db.store, db.clock)


def test_seed_creates_expected_objects(db):
    assert db.seeded["customers"] == 6
    assert db.seeded["plans"] == 4          # 4 gói hosting
    assert db.seeded["instances"] == 7      # 7 website fixture
    assert db.seeded["contracts"] == 7
    assert db.seeded["backups"] == 1
    conn = db.store.connect()
    # HĐ của INST-H6 đã hết hạn -> phải có status expired
    c = conn.execute(
        "SELECT status FROM contracts WHERE contract_id='HD-H06'").fetchone()
    assert c["status"] == "expired"
    assert conn.execute("SELECT COUNT(*) n FROM site_instances").fetchone()["n"] == 7


def test_catalog_prices_are_integers_vnd(db):
    svc = _svc(db)
    basic = svc.lookup_plan("HOST-BASIC")
    assert basic["price_vnd"] == 150_000
    assert isinstance(basic["price_vnd"], int)
    assert basic["currency"] == "VND"
    pro = svc.lookup_plan("HOST-PRO")
    assert pro["price_vnd"] == 450_000
    assert pro["site_limit"] == 5


def test_quote_upgrade_is_price_difference_not_proportional(db):
    """Nâng gói = CHÊNH LỆCH GIÁ THÁNG (không tính % theo ngày còn lại)."""
    svc = _svc(db)
    q = svc.quote_upgrade("HOST-BASIC", "HOST-PRO", db.clock.now())
    assert q["amount_vnd"] == 300_000      # 450.000 - 150.000
    assert svc.quote_upgrade("HOST-PRO", "HOST-BASIC", db.clock.now()) is None


def test_A02_order_created_awaiting_payment(db):
    """A02: mua gói đầy đủ -> tạo một order; chưa paid thì chưa cấp website."""
    svc = _svc(db)
    before = db.store.connect().execute(
        "SELECT COUNT(*) n FROM orders WHERE customer_id='KH-001'"
    ).fetchone()["n"]
    oid = svc.create_order("case_x", "KH-001", "HOST-PRO", "new", 450_000)
    assert oid is not None
    row = db.store.get_order(oid)
    assert row["status"] == "awaiting_payment"
    assert row["amount_vnd"] == 450_000
    # chưa paid -> chưa có website
    n = db.store.connect().execute(
        "SELECT COUNT(*) n FROM site_instances WHERE contract_id=?", (oid,)
    ).fetchone()["n"]
    assert n == 0


def test_A03_issue_site_after_paid(db):
    """A03: payment hợp lệ -> cấp đúng website/owner/gói/hạn dùng."""
    svc = _svc(db)
    oid = svc.create_order("case_y", "KH-003", "HOST-PRO", "new", 450_000)
    pay = svc.register_payment(oid, 450_000, "VND", "TXN-A03", db.clock.now())
    assert pay["ok"] is True
    out = svc.issue_instance(oid, "KH-003", db.clock.now())
    assert out["ok"] is True
    row = db.store.connect().execute(
        "SELECT * FROM site_instances WHERE instance_id = ?", (out["instance_id"],)
    ).fetchone()
    assert row["customer_id"] == "KH-003"
    assert row["plan_id"] == "HOST-PRO"
    assert row["status"] == "active"
    assert row["quota_limit_mb"] == 50 * 1024
    assert row["site_limit"] == 5
    # hợp đồng mới = issued + duration_days
    from src.clock import parse_iso
    delta = parse_iso(row["ssl_expires_at"]) - parse_iso(row["created_at"])
    assert delta.days == 90


def test_A03_issue_is_idempotent_per_order(db):
    """Mỗi đơn chỉ 1 website; gọi lại không tạo website thứ 2."""
    svc = _svc(db)
    oid = svc.create_order("case_z", "KH-003", "HOST-PRO", "new", 450_000)
    svc.register_payment(oid, 450_000, "VND", "TXN-IDEM", db.clock.now())
    first = svc.issue_instance(oid, "KH-003", db.clock.now())
    second = svc.issue_instance(oid, "KH-003", db.clock.now())
    assert first["instance_id"] == second["instance_id"]
    assert "duplicate" in (second.get("note") or "")
    n = db.store.connect().execute(
        "SELECT COUNT(*) n FROM site_instances WHERE contract_id=?", (oid,)
    ).fetchone()["n"]
    assert n == 1


def test_A05_wrong_amount_does_not_pay(db):
    svc = _svc(db)
    oid = svc.create_order("case_x", "KH-003", "HOST-BASIC", "new", 150_000)
    res = svc.register_payment(oid, 999_999, "VND", "TXN-BAD", db.clock.now())
    assert res["ok"] is False
    assert res["error_code"] == "AMOUNT_MISMATCH"
    assert db.store.get_order(oid)["status"] == "awaiting_payment"


def test_A05_wrong_currency_does_not_pay(db):
    svc = _svc(db)
    oid = svc.create_order("case_y", "KH-003", "HOST-BASIC", "new", 150_000)
    res = svc.register_payment(oid, 150_000, "USD", "TXN-BAD2", db.clock.now())
    assert res["ok"] is False
    assert res["error_code"] == "WRONG_CURRENCY"


def test_A13_wrong_owner_cannot_issue(db):
    """Sai owner: KH-999 không được cấp website cho order của KH-003."""
    svc = _svc(db)
    oid = svc.create_order("case_w", "KH-003", "HOST-PRO", "new", 450_000)
    svc.register_payment(oid, 450_000, "VND", "TXN-OWN", db.clock.now())
    out = svc.issue_instance(oid, "KH-999", db.clock.now())
    assert out["ok"] is False
    assert out["error_code"] == "ORDER_WRONG_OWNER"


def test_A30_paid_after_expiry_is_not_issued(db):
    """Paid event đến sau order expiry -> không tự cấp, đánh dấu cần xem xét."""
    svc = _svc(db)
    # Tạo đơn rồi đẩy thời hạn về quá khứ (giả lập đơn đã hết hạn)
    oid = svc.create_order("case_exp", "KH-003", "HOST-PRO", "new", 450_000)
    db.store.connect().execute(
        "UPDATE orders SET expires_at = ? WHERE order_id = ?",
        ((db.clock.now() - timedelta(hours=1)).isoformat(), oid))
    res = svc.register_payment(oid, 450_000, "VND", "TXN-LATE", db.clock.now())
    assert res["ok"] is False
    assert res["error_code"] == "ORDER_EXPIRED"
    assert res["disposition"] == "review"
    assert db.store.get_order(oid)["status"] == "expired"
    n = db.store.connect().execute(
        "SELECT COUNT(*) n FROM site_instances WHERE contract_id=?", (oid,)
    ).fetchone()["n"]
    assert n == 0


def test_diagnose_quota_exceeded(db):
    """INST-H2: quota 100% -> QUOTA_EXCEEDED (sinh nhánh nâng gói)."""
    svc = _svc(db)
    out = svc.diagnose("INST-H2", db.clock.now())
    assert out["diagnosis"] == SiteDiagnosis.QUOTA_EXCEEDED.value


def test_diagnose_expired(db):
    """INST-H6: hợp đồng hết hạn -> EXPIRED."""
    svc = _svc(db)
    out = svc.diagnose("INST-H6", db.clock.now())
    assert out["diagnosis"] == SiteDiagnosis.EXPIRED.value


def test_diagnose_unknown_contract(db):
    svc = _svc(db)
    out = svc.diagnose("INST-NOPE", db.clock.now())
    assert out["diagnosis"] == SiteDiagnosis.UNKNOWN_CONTRACT.value


def test_diagnose_ssl_expired(db):
    """INST-H3: SSL hết hạn -> SSL_EXPIRED (nhánh restart, KHÔNG nhánh nâng gói)."""
    svc = _svc(db)
    out = svc.diagnose("INST-H3", db.clock.now())
    assert out["diagnosis"] == SiteDiagnosis.SSL_EXPIRED.value


def test_inspect_site_hides_other_customer(db):
    """A13-ish: website người khác không lộ."""
    svc = _svc(db)
    out = svc.inspect_instance("INST-H2", "KH-001")
    assert out["ok"] is False
    assert out["error_code"] == "INSTANCE_NOT_OWNED_BY_CUSTOMER"


def test_self_transfer_limit_30_days(db):
    """Giữ tên test cũ (luận văn trích dẫn) nhưng ý nghĩa đã đổi sang
    giới hạn restart 24h của lớp hosting."""
    from src.business.hosting_policy import RESTART_COOLDOWN_HOURS
    assert RESTART_COOLDOWN_HOURS == 24
    now = db.clock.now()
    svc = _svc(db)
    # INST-H7: restart 0 ngày trước -> không được restart lại
    out = svc.restart("INST-H7", "KH-001", now)
    assert out["ok"] is False
    assert out["error_code"] == "RESTART_COOLDOWN_ACTIVE"
    # INST-H1: chưa restart lần nào -> được
    out2 = svc.restart("INST-H1", "KH-001", now)
    assert out2["ok"] is True


def test_condition_quoted_price_lte():
    assert condition_quoted_price_lte(100_000, 120_000) is True
    assert condition_quoted_price_lte(130_000, 120_000) is False
    assert condition_quoted_price_lte(None, 120_000) is False
