"""
Test scope v2 (tuần 11 - P0).

Phạm vi nghiệp vụ đã chốt: đúng 3 nhóm
  - order_purchase : mua gói / nâng gói / gia hạn / đổi phương thức TT
  - tech_support   : sự cố website (restart / sao lưu / khôi phục / nâng gói do đầy)
  - out_of_scope   : việc khác -> chuyển bộ phận, KHÔNG đoán

Và quan trọng: email "website đầy dung lượng, muốn nâng gói" là HỖ TRỢ
dẫn tới nhánh nâng gói (hosting_support_v1), KHÔNG phải MUA gói mới
(hosting_order_v1) - nếu sai thì hệ thống tạo website thứ 2 thay vì nâng
gói website đang có.
"""

import json
from pathlib import Path

import pytest

from src.models.v2 import IntentGroup
from src.services.intent_router import classify_by_rules

SOP_DIR = Path("data/sops")


# ------------------------------------------------------------ scope 3 nhóm
@pytest.mark.parametrize("text,expected", [
    # --- tech_support (sự cố) ---
    ("Website không hoạt động, giúp tôi restart ạ", IntentGroup.TECH_SUPPORT),
    ("Website của tôi bị lỗi SSL, xin khôi phục dữ liệu ạ", IntentGroup.TECH_SUPPORT),
    ("Website chậm quá, dung lượng có vấn đề ạ", IntentGroup.TECH_SUPPORT),
    # --- order_purchase (mua) ---
    ("Tôi muốn mua gói hosting mới", IntentGroup.ORDER_PURCHASE),
    ("Tôi muốn nâng gói lên HOST-PRO", IntentGroup.ORDER_PURCHASE),
    ("Cho tôi báo giá gói hosting ạ", IntentGroup.ORDER_PURCHASE),
    # --- out_of_scope ---
    ("Tôi cần xuất hóa đơn tháng trước", IntentGroup.OUT_OF_SCOPE),
    ("Xin đổi địa chỉ thanh toán trên hợp đồng", IntentGroup.OUT_OF_SCOPE),
    ("Vấn đề thuế của công ty tôi", IntentGroup.OUT_OF_SCOPE),
])
def test_scope_3_nhom(text, expected):
    assert classify_by_rules(text).intent == expected


def test_unknown_khi_khong_co_từ_khoá():
    r = classify_by_rules("Chào bạn, hôm nay thời tiết thế nào")
    assert r.intent == IntentGroup.UNKNOWN
    assert r.needs_clarification is True
    assert r.confidence == 0.0


# ----------------------------------------------- BUG 06/11 (đã sửa)
def test_out_of_scope_thang_khi_trung_diem():
    """'đổi địa chỉ thanh toán' chạm cả 'thanh toán' (mua) lẫn 'đổi địa chỉ'.

    Trước đây max() chọn order_purchase -> chạy nhầm quy trình mua.
    """
    r = classify_by_rules("Xin đổi địa chỉ thanh toán trên hợp đồng")
    assert r.intent == IntentGroup.OUT_OF_SCOPE


def test_email_dung_dung_luong_nang_goi_la_HỖ_TRỘ_không_phai_MUA():
    """BUG 06/11 quan trọng nhất.

    'website đầy dung lượng, muốn nâng gói' vừa có dấu hiệu sự cố vừa có
    hành động mua -> phải là TECH_SUPPORT (nhánh nâng gói trong
    hosting_support_v1), KHÔNG phải ORDER_PURCHASE (hosting_order_v1).
    """
    r = classify_by_rules("Website của tôi đã đầy dung lượng, "
                          "tôi muốn nâng gói lên HOST-PRO ạ")
    assert r.intent == IntentGroup.TECH_SUPPORT, \
        "sai -> hệ thống sẽ tạo website thứ 2 thay vì nâng gói website cũ"


def test_từ_khoá_trung_tính_không_được_đếm_cho_nhóm_mua():
    """'website'/'hosting' xuất hiện ở CẢ hai nhóm -> không được ưu tiên mua."""
    r = classify_by_rules("Website của tôi có vấn đề, giúp tôi kiểm tra ạ")
    assert r.intent != IntentGroup.ORDER_PURCHASE


# --------------------------------------------------------------- SOP mới
def test_sop_order_purchase_tồn_tại_và_hợp_lệ():
    p = SOP_DIR / "sop_order_purchase.json"
    assert p.exists(), "thiếu SOP mua/nâng gói"
    d = json.loads(p.read_text(encoding="utf-8"))
    assert d["workflow"] == "order_purchase"
    assert d["version"] == "v2"
    assert len(d["steps"]) >= 5
    assert d["approval_required"] is True
    # phải nêu đủ 5 ngưỡng duyệt
    text = json.dumps(d, ensure_ascii=False)
    for n in ["12 tháng", "2.000.000", "24 tháng", "30 ngày"]:
        assert n in text, f"SOP phải nêu ngưỡng {n}"


def test_sop_technical_support_v2_tồn_tại_và_hợp_lệ():
    p = SOP_DIR / "sop_technical_support_v2.json"
    assert p.exists(), "thiếu SOP hỗ trợ v2"
    d = json.loads(p.read_text(encoding="utf-8"))
    assert d["workflow"] == "technical_support"
    assert d["supersedes"] == "sop_technical_support"
    # phải nêu các mã chẩn đoán đúng như hosting_policy
    for code in ["QUOTA_EXCEEDED", "SSL_EXPIRED", "IN_RESTART_WINDOW",
                 "DOWN_AFTER_RESTART", "EXPIRED"]:
        assert code in d["diagnosis_codes"]
    # phải nói rõ: đọc DB chứ không tin lời khách
    assert "LỜI KHÁCH NÓI" in json.dumps(d, ensure_ascii=False)


def test_2_sop_link_lẫn_nhau():
    a = json.loads((SOP_DIR / "sop_order_purchase.json").read_text(encoding="utf-8"))
    b = json.loads((SOP_DIR / "sop_technical_support_v2.json").read_text(encoding="utf-8"))
    assert "sop_technical_support_v2" in a["related_process_ids"]
    assert "sop_order_purchase_v2" in b["related_process_ids"]

def test_nâng_gói_đơn_thuần_đi_workflow_đơn_nhưng_vẫn_giữ_website_cũ(db):
    """Khách CHỦ ĐỘNG email 'nâng gói' (không kèm sự cố).

    Intent = order_purchase -> workflow hosting_order_v1 (KHÔNG phải
    hosting_support_v1). Dù vậy nhánh upgrade phải GIỮ website cũ:
    domain không đổi, không tạo website thứ 2.

    KH-002 đang có INST-H2 (HOST-BASIC, domain shop-chau.vn). Nâng lên
    HOST-PRO = chênh 300.000đ (dưới ngưỡng báo giá cũ 2tr), nhưng paid upgrade
    vẫn cần approval Web Ops theo chính sách C3 mới.
    """
    from tests.conftest import paid_event
    case_id, [g] = db.goals("KH-002", [
        {"intent": "order_purchase", "action": "purchase",
         "entities": {"order_type": "upgrade", "plan_id": "HOST-PRO",
                      "from_plan_id": "HOST-BASIC"}}])
    db.engine.run_due(case_id)
    conn = db.store.connect()
    row = conn.execute(
        "SELECT json_extract(outputs,'$.order_id') o FROM action_receipts"
        " WHERE case_id=? AND action_type='hosting.order.create'",
        (case_id,)).fetchone()
    assert row is not None, "phải tạo được đơn nâng gói"
    order = db.store.get_order(row["o"])
    assert order["order_type"] == "upgrade"
    assert order["amount_vnd"] == 300_000, \
        "nâng gói = CHÊNH LỆC, không phải giá trọn gói mới"
    t = conn.execute(
        "SELECT state FROM tasks WHERE case_id=? AND handler='hosting.site.issue'",
        (case_id,)).fetchone()
    assert t["state"] == "waiting", "chưa thanh toán thì chưa cấp website"

    # khách thanh toán -> CHỜ NHÂN VIÊN DUYỆT (STAFF_UPGRADE_AFTER_PAYMENT)
    # -> duyệt -> site.issue mới chạy.
    ev = paid_event(case_id, order["order_id"], amount=300_000, clock=db.clock)
    db.store.insert_event(ev)
    db.engine.resume_from_event(ev)
    db.engine.run_due(case_id)

    # Sau paid: site.issue CHƯA chạy, task đang chờ approval nhân viên.
    t = conn.execute(
        "SELECT state, wait_reason FROM tasks WHERE case_id=?"
        " AND handler='hosting.site.issue'", (case_id,)).fetchone()
    assert t["state"] == "waiting" and t["wait_reason"] == "approval", \
        "sau paid, nâng gói phải chờ nhân viên duyệt"
    appr = conn.execute(
        "SELECT approval_id FROM approvals WHERE case_id=?"
        " AND decision IS NULL ORDER BY created_at DESC LIMIT 1",
        (case_id,)).fetchone()
    assert appr is not None, "phải có approval chờ sau paid"

    # nhân viên duyệt -> approval.decided -> site.issue chạy.
    from src.models.v2 import DomainEvent
    from src.storage.sqlite_store import new_id
    db.store.decide_approval(appr["approval_id"], "approved", "nv-web")
    aev = DomainEvent(
        event_id=new_id("evt"), source="web_ops",
        external_event_id=new_id("ext"), type="approval.decided",
        case_id=case_id, actor="nv-web", occurred_at=db.clock.now(),
        payload={"approval_id": appr["approval_id"], "decision": "approved"})
    db.store.insert_event(aev)
    db.engine.resume_from_event(aev)
    db.engine.run_due(case_id)

    insts = conn.execute(
        "SELECT instance_id, plan_id, domain FROM site_instances"
        " WHERE customer_id='KH-002'").fetchall()
    assert len(insts) == 1, "nâng gói KHÔNG tạo website thứ 2"
    assert insts[0]["plan_id"] == "HOST-PRO"
    assert insts[0]["domain"] == "shop-chau.vn", "domain phải giữ nguyên"


def test_nâng_gói_khách_1_website_hệ_thống_tự_suy_được_gói_cũ(db):
    """Không có from_plan_id trong email, nhưng khách CHỈ có 1 website
    -> hệ thống tự suy ra gói hiện tại từ DB, KHÔNG cần hỏi lại khách.

    (workflow hosting_order_v1 không có task hosting.site.check, nên phải
    đọc thẳng DB - fallback sửa 06/11.)
    """
    case_id, [g] = db.goals("KH-002", [
        {"intent": "order_purchase", "action": "purchase",
         "entities": {"order_type": "upgrade", "plan_id": "HOST-PRO"}}])
    db.engine.run_due(case_id)
    conn = db.store.connect()
    row = conn.execute(
        "SELECT json_extract(outputs,'$.order_id') o FROM action_receipts"
        " WHERE case_id=? AND action_type='hosting.order.create'",
        (case_id,)).fetchone()
    assert row is not None, "khách 1 website -> tự suy ra được, phải tạo đơn"
    order = db.store.get_order(row["o"])
    assert order["from_product_id"] == "HOST-BASIC", "gói cũ lấy từ DB"
    assert order["amount_vnd"] == 300_000


def test_nâng_gói_khách_nhiều_website_phải_hỏi_khách_không_fail(db):
    """BUG tuần 11 P1: khách có NHIỀU website mà email không chỉ rõ nâng gói
    nào -> hệ thống KHÔNG biết gói cũ.

    Lẽ ra phải HỎI khách (wait: customer_info), KHÔNG phải fail thẳng
    (fail = lỗi kỹ thuật lộ ra ngoài, khách không biết phải làm gì).
    KH-001 có 2 website: INST-H1 (BASIC) + INST-H7 (PRO).
    """
    case_id, [g] = db.goals("KH-001", [
        {"intent": "order_purchase", "action": "purchase",
         "entities": {"order_type": "upgrade", "plan_id": "HOST-PRO"}}])
    db.engine.run_due(case_id)
    conn = db.store.connect()
    t = conn.execute(
        "SELECT state, wait_reason FROM tasks WHERE case_id=?"
        " AND handler='hosting.order.create'", (case_id,)).fetchone()
    assert t["state"] == "waiting", \
        "khách nhiều website -> phải CHỜ hỏi khách, không phải failed"
    assert t["wait_reason"] == "customer_info"
    # chưa đủ thông tin -> chưa hành động (không tạo đơn)
    n = conn.execute(
        "SELECT COUNT(*) n FROM orders WHERE customer_id='KH-001'"
        " AND product_id='HOST-PRO'").fetchone()["n"]
    assert n == 0, "chưa hỏi được khách thì KHÔNG tạo đơn"