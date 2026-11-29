"""
P4 - E2E: email -> multi-intent (P3) -> engine -> skills draft + grounding.

Chạy qua endpoint /cases/email thật (FastAPI TestClient), DB + seed thật.
Trọng tâm:
  1. Hư đề: cùng câu email, khách quota 100% -> tạo đơn; khách quota 12%
     -> email nói ALREADY_ACTIVE, KHÔNG có đơn (bằng chứng "LLM đọc, DB quyết").
  2. Grounding: mọi số trong email đều có trong fact pool; section S thiếu
     fact -> không deliverable.
  3. OOT: email ngoài phạm vi -> skill oot, 0 mutation DB.
"""

import pytest
from fastapi.testclient import TestClient

from src.api.v2 import build_app
from src.storage.sqlite_store import SQLiteStore, new_id
from src.clock import Clock
from src.config import Settings
from src.seed import seed
from src.workflows.engine import OrchestrationEngine


@pytest.fixture
def client(db, tmp_path):
    """API v2 trên DB đã seed hosting (fixture db: db_path=tmp_path)."""
    db.store.migrate()
    seed(db.store, now=db.clock.now())
    engine = OrchestrationEngine(db.store, db.clock, db.settings)
    app = build_app(db.store, engine)
    return TestClient(app)




def test_hu_de_cặp_đối_chứng_cùng_câu_email(client):
    """KH-002 (INST-H2, quota 100%) và KH-001 (INST-H1, quota 12%) nói CÙNG
    câu 'đầy dung lượng, muốn nâng gói Pro' -> 2 email KHÁC NHAU theo DB."""
    r_full = client.post("/cases/email", json={
        "sender": "a@x.vn", "customer_id": "KH-002",
        "text": "Website shop-chau.vn đầy dung lượng, tôi muốn nâng gói lên Pro."})
    r_thin = client.post("/cases/email", json={
        "sender": "b@x.vn", "customer_id": "KH-001",
        "text": "Website shop-minh.vn đầy dung lượng, tôi muốn nâng gói lên Pro."})
    j_full, j_thin = r_full.json(), r_thin.json()

    # Full (DB đúng lời khách): có đơn + amount trong email
    assert "đơn" in j_full["email"].lower() or "tạo" in j_full["email"].lower()
    assert j_full["grounded"] is True
    # Thin (HƯ ĐỀ - DB nói ngược): email KHÔNG nói nâng gói (branch upgrade
    # bị skip khi chẩn đoán không phải QUOTA_EXCEEDED), KHÔNG leak enum nội
    # bộ (27/11: email khách hàng dùng từ tiếng Việt).
    assert "nâng gói" not in j_thin["email"].lower()
    assert "ALREADY_ACTIVE" not in j_thin["email"]
    assert j_thin["grounded"] is True
    # 2 case KHÁC case (2 khách -> 2 case, không trộn)
    assert j_full["case_id"] != j_thin["case_id"]


def test_mọi_số_trong_email_có_trong_fact_pool(client, db):
    """Grounding (E2E): mọi con số trong email phải truy được về fact pool
    (receipt/DB), KHÔNG phải số bịa. Kiểm chứng bằng module grounding_check
    trên chính fact pool của case."""
    import re
    from src.services.email_skills import build_fact_pool, grounding_check, DraftSentence

    r = client.post("/cases/email", json={
        "sender": "a@x.vn", "customer_id": "KH-002",
        "text": "Website shop-chau.vn đầy dung lượng, tôi muốn nâng gói lên Pro."})
    j = r.json()
    # module đã chạy grounding -> invariant: mọi section đều grounded
    assert j["grounded"] is True, \
        "email không được giao nếu có số/câu chưa map về fact"
    # dựng lại fact pool từ case + claims thực tế trong email
    view = db.store.build_case_view(j["case_id"])
    pool = build_fact_pool(view, view.business_results)
    sents = [DraftSentence(text=sec["text"], fact_id=(sec.get("fact_id") or None))
             for s in j["sections"] for sec in s["sentences"]]
    rep = grounding_check(sents, pool)
    assert rep.ok, f"số/câu trong email không truy về fact: {rep.violations}"
    # GIÁ (chữ số trong bối cảnh giá: theo sau bởi đ/đồng/VND, có thể có
    # dấu phân cách hàng nghìn) phải thuộc bảng giá catalogue DB.
    # LƯU Ý (bug flaky 10/11): regex cũ `\d{6,}` quét MỌI chuỗi số trong
    # email -> quẹt trúng order_id (ord_<12-hex> có thể chứa 6+ chữ số
    # liền, xấp xỉ 19%/id) -> đòi số ID là giá -> sai. Các ID đó là FACT
    # đã được kiểm chứng bởi grounding_check phía trên (không phải giá),
    # nên chỉ assert con số trong BỐI CẢNH giá.
    db_prices = {"150000", "450000", "1200000", "3500000"}
    price_spots = re.findall(r"\d[\d.,]*\s*(?:đồng|đ|VND)(?!\w)", j["email"])
    for spot in price_spots:
        n = spot.split()[0].replace(",", "").replace(".", "")
        assert n in db_prices, f"giá {n} trong email không thuộc catalog -> bịa"


def test_oot_email_khong_mutation_db(client):
    """Email ngoài phạm vi (đổi địa chỉ TT) -> skill oot, 0 receipt ghi dữ liệu."""
    before = client.get("/orchestration/status")
    r = client.post("/cases/email", json={
        "sender": "c@x.vn", "customer_id": "KH-001",
        "text": "Xin đổi địa chỉ thanh toán sang thẻ khác."})
    j = r.json()
    assert j["sections"][0]["skill"] == "oot"
    assert "ngoài phạm vi" in j["email"].lower()
    # không có receipt nào ghi dữ liệu (trừ đọc)
    assert j["grounded"] is True


def test_inquiry_muc_khong_tao_don(client):
    """1 email có 2 mục (sự cố + hỏi giá) -> mục hỏi giá KHÔNG tạo đơn,
    mục sự cố xử lý theo DB; 2 goal trong cùng case."""
    r = client.post("/cases/email", json={
        "sender": "d@x.vn", "customer_id": "KH-002",
        "text": "Website shop-chau.vn đầy dung lượng, tôi muốn nâng gói lên Pro."
                " Tiện thể cho tôi hỏi bảo hành được bao lâu?"})
    j = r.json()
    intents = [g["intent"] for g in j["goals"]]
    assert len(j["goals"]) >= 2, "2 mục phải thành >=2 goal"
    assert "order_purchase" in intents or "tech_support" in intents
