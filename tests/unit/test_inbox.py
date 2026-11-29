"""
Test P5 - Inbox + MockInbox (deterministic cho E0-E4) + GmailAdapter
(typed error offline) + MailProcessor (dedup, không đoán khách, P4 grounded).

`db` fixture (conftest) = TempDB đã seed hosting (customers KH-001..005
có email thật, site_instances + catalog đầy đủ).
"""

import pytest

from src.services.inbox import MockInbox, EmailMessage
from src.services.gmail_adapter import GmailAdapter, GmailError
from src.services.mail_pipeline import MailProcessor


def _mp(db, inbox=None):
    inbox = inbox or MockInbox()
    return MailProcessor(db.store, db.engine, inbox), inbox


# ------------------------------------------------------------ MockInbox
def test_mock_inbox_fifo_and_mark():
    mb = MockInbox([EmailMessage("m1", "a@x.vn", "1"),
                    EmailMessage("m2", "b@x.vn", "2"),
                    EmailMessage("m3", "c@x.vn", "3")])
    assert [m.msg_id for m in mb.list_unread()] == ["m1", "m2", "m3"]
    mb.mark_processed("m2", "case_x")
    assert [m.msg_id for m in mb.list_unread()] == ["m1", "m3"]
    assert mb.case_for("m2") == "case_x" and mb.case_for("m1") is None


def test_mock_inbox_no_duplicate_id():
    mb = MockInbox([EmailMessage("m1", "a@x.vn", "x")])
    with pytest.raises(ValueError):
        mb.enqueue(EmailMessage("m1", "b@x.vn", "y"))


def test_email_text_includes_subject():
    m = EmailMessage("m1", "a@x.vn", "body", subject="[KH-002] sự cố")
    assert "[KH-002] sự cố" in m.text() and "body" in m.text()


# ------------------------------------------------------------ GmailAdapter
def test_gmail_no_credential_is_typed_error():
    g = GmailAdapter(access_token=None)
    with pytest.raises(GmailError) as ei:
        g.list_unread()
    assert "NO_CRED" in str(ei.value)


def test_gmail_mark_processed_no_credential_typed():
    g = GmailAdapter(access_token=None)
    with pytest.raises(GmailError) as ei:
        g.mark_processed("mid1", "case_1")
    assert "NO_CRED" in str(ei.value)


def test_gmail_case_map_survives_api_failure():
    """map trong phiên (trace) ghi TRƯỚC khi gọi API -> lỗi API không
    mất trace msg->case."""
    g = GmailAdapter(access_token="fake")
    try:
        g.mark_processed("mid1", "case_1")
    except GmailError:
        pass
    assert g.case_for("mid1") == "case_1"


# -------------------------------------------------------- MailProcessor
def test_unknown_sender_creates_no_case(db):
    """Người gửi KHÔNG có trong customers, hỏi HỖ TRỢ (không mua):
    (17/11) -> 'new_customer_support': KHÔNG bịa customer_id/instance,
    NHƯNG tạo case (customer_id=None) + escalation NO_ACCOUNT + email
    hướng dẫn (đăng ký lại / mua gói) - không còn im lặng drop."""
    mp, inbox = _mp(db)
    inbox.enqueue(EmailMessage("mx", "congkhongco@example.vn", "giúp web tôi với"))
    r = mp.process_one(inbox.all_messages()[0])
    assert r.status == "new_customer_support" and r.case_id is not None
    c = db.store.connect().execute(
        "SELECT customer_id FROM cases WHERE case_id=?",
        (r.case_id,)).fetchone()
    assert c["customer_id"] is None, "khong biai customer_id"
    # email huong dan da ghi outbox (khach nhan duoc, khong mat im)
    assert len(db.store.get_outbox(r.case_id)) == 1


def test_dedup_idempotent_no_case_duplicate(db):
    """Cùng msg_id gửi 2 lần -> 1 case duy nhất (idempotent: không nhân
    đôi đơn/receipt)."""
    mp, inbox = _mp(db)
    inbox.enqueue(EmailMessage("md1", "baochau@example.vn",
                               "Website shop-chau.vn đầy dung lượng, tôi muốn nâng gói lên Pro."))
    r1 = mp.process_one(inbox.all_messages()[0])
    n1 = db.store.connect().execute("SELECT COUNT(*) c FROM cases").fetchone()["c"]
    nrec1 = db.store.connect().execute(
        "SELECT COUNT(*) c FROM action_receipts WHERE case_id=?",
        (r1.case_id,)).fetchone()["c"]
    r2 = mp.process_one(inbox.all_messages()[0])
    n2 = db.store.connect().execute("SELECT COUNT(*) c FROM cases").fetchone()["c"]
    nrec2 = db.store.connect().execute(
        "SELECT COUNT(*) c FROM action_receipts WHERE case_id=?",
        (r1.case_id,)).fetchone()["c"]
    assert r1.status == "processed" and r2.status == "dedup"
    assert r1.case_id == r2.case_id
    assert n1 == n2 == 1 and nrec1 == nrec2 > 0


def test_known_sender_grounded_email(db):
    """Khách thật -> processed + email P4 grounded (giá 450000 từ catalog)."""
    mp, inbox = _mp(db)
    inbox.enqueue(EmailMessage("md2", "baochau@example.vn",
                               "Website shop-chau.vn đầy dung lượng, tôi muốn nâng gói lên Pro."))
    r = mp.process_one(inbox.all_messages()[0])
    assert r.status == "processed" and r.grounded is True
    assert "450000" in r.email or "tạo đơn" in r.email.lower()


def test_oot_email_no_write_receipt(db):
    """Email ngoài phạm vi -> skill oot, KHÔNG có receipt ghi dữ liệu
    (order.create vắng)."""
    mp, inbox = _mp(db)
    inbox.enqueue(EmailMessage("md3", "minhanh@example.vn", "Xin đổi địa chỉ thanh toán."))
    r = mp.process_one(inbox.all_messages()[0])
    assert r.status == "processed" and "ngoài phạm vi" in r.email.lower()
    assert db.store.connect().execute(
        "SELECT COUNT(*) c FROM action_receipts WHERE case_id=? "
        "AND action_type='hosting.order.create'", (r.case_id,)).fetchone()["c"] == 0


def test_batch_process_mixed_inbox(db):
    """Xử lý cả inbox (list_unread -> process_one) : processed/oot/
    unknown_sender đúng nhau.

    (16/11) unknown_sender giờ ĐƯỢC mark_processed("__unknown__") - sentinel
    CHỐNG QUAY VÒNG: agent chạy thật (Gmail) đọc lại cùng email mỗi poll,
    nếu không mark thì 'ingested' lặp vô hạn (bug đã xảy ra trên log).
    Sentinel ≠ customer: KHÔNG tạo case, KHÔNG bịa customer_id, KHÔNG gửi
    email cho người lạ - chỉ đánh dấu 'đã thấy, chờ nhân viên định tuyến'."""
    mp, inbox = _mp(db)
    inbox.enqueue(EmailMessage("b1", "baochau@example.vn", "Website shop-chau.vn không chạy, cần restart."))
    inbox.enqueue(EmailMessage("b2", "congkhongco@example.vn", "giúp tôi"))
    msgs = inbox.list_unread()
    records = [mp.process_one(m) for m in msgs]
    by_status = {r.status for r in records}
    # (17/11) b2 "giúp tôi" (người lạ, không mua) -> new_customer_support
    assert "processed" in by_status and "new_customer_support" in by_status
    # b2: co case (customer_id=None) + mark_processed(case) choi re-ingest
    r_b2 = [r for r in records if r.msg_id == "b2"][0]
    assert inbox.case_for("b2") == r_b2.case_id
    # ingest lại email b2 -> dedup (idempotent), khong tao case thu 2
    r2 = mp.process_one(inbox.all_messages()[1])
    assert r2.status == "dedup" and r2.case_id == r_b2.case_id
    # b1 (khách thật): vẫn có case thật, không bị ảnh hưởng bởi sentinel
    assert any(r.case_id and r.status == "processed" for r in records)
