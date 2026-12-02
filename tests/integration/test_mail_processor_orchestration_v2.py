"""E2E boundary: inbound email -> goals -> V2 plan -> outbox grounded report."""
import json
from pathlib import Path

import pytest

from src.business.local_site_data import LocalSiteData, content_hash
from src.business.vps_backend import LocalWebHostingBackend
from src.models.v2 import DomainEvent
from src.services.email_skills import load_skills, plan_email_response
from src.services.inbox import EmailMessage, MockInbox
from src.services.mail_pipeline import MailProcessor
from src.seed_hosting import seed_hosting
from src.storage.sqlite_store import new_id


def _processor(db):
    seed_hosting(db.store, now=db.clock.now())
    db.settings.orchestration_v2 = True
    inbox = MockInbox()
    return MailProcessor(db.store, db.engine, inbox, skills_dir=Path("data/skills")), inbox


@pytest.mark.parametrize("use_reference", [True, False])
def test_gmail_reply_continues_its_original_website_check(db, use_reference):
    mp, inbox = _processor(db)
    sender = "minhanh@example.vn"
    original = EmailMessage("missing-domain", sender, "Website của tôi thỉnh thoảng lỗi. Nhờ kiểm tra giúp tôi.")
    inbox.enqueue(original)
    first = mp.process_one(original)
    assert first.state == "waiting"
    db.store.update_outbox(first.outbox_id, "sent", gmail_thread_id="thread1")
    reference = f"<{first.outbox_id}@totnghiep.local>" if use_reference else "<google@example.vn>"
    followup = EmailMessage("followup", sender, "Tên miền của tôi là shop-minh.vn.",
                            subject="Re: Tra loi yeu cau hoi cho", in_reply_to=reference, thread_id="thread1")
    inbox.enqueue(followup)
    continued = mp.process_one(followup)
    assert continued.case_id == first.case_id
    assert continued.state == "completed"
    assert [row["handler"] for row in db.store.get_tasks(first.case_id)] == ["hosting.site.check"]
    assert len(db.store.get_outbox(first.case_id)) == 2


def test_single_email_can_restore_one_site_check_another_and_quote_catalog(db):
    mp, inbox = _processor(db)
    message = EmailMessage(
        "two-sites", "minhanh@example.vn",
        "Khôi phục lại dữ liệu web shop-minh.vn và kiểm tra trạng thái web shop-minh-vps.vn "
        "và cho tôi biết giá các gói hosting.",
    )
    inbox.enqueue(message)
    rec = mp.process_one(message)
    assert rec.goals == 3 and rec.state == "waiting"
    receipts = db.store.get_receipts(rec.case_id)
    assert {json.loads(row["outputs"])["instance_id"] for row in receipts
            if row["action_type"] == "hosting.site.check"} == {"INST-H1", "INST-H7"}
    quote, = [json.loads(row["outputs"]) for row in receipts if row["action_type"] == "hosting.plan.lookup"]
    assert len(quote["catalog"]) == 4
    assert len([row for row in db.store.get_tasks(rec.case_id) if row["wait_reason"] == "approval"]) == 1


def test_email_restart_enters_v2_plan_and_waits_sla(db):
    mp, inbox = _processor(db)
    msg = EmailMessage(msg_id="e2e-restart-1", sender="minhanh@example.vn",
                       subject="shop-minh.vn cần khởi động lại",
                       body="Website shop-minh.vn đang không chạy, vui lòng khởi động lại.")
    inbox.enqueue(msg)
    rec = mp.process_one(msg)
    assert rec.status == "processed"
    assert rec.grounded is True
    assert rec.state == "waiting"
    task_handlers = [r["handler"] for r in db.store.get_tasks(rec.case_id)]
    assert "hosting.postcondition.verify" in task_handlers
    # (27/11) Email ban dau da bo ket noi bo "Ke hoach xu ly" va
    # enum/SLO task; chi con cau cham soc khach hang.
    assert "Chúng tôi đã tiếp nhận yêu cầu hỗ trợ" in rec.email
    assert "Kế hoạch xử lý" not in rec.email


@pytest.mark.parametrize(("sender", "domain", "body", "subject"), [
    ("minhanh@example.vn", "shop-chau.vn", "Vui lòng khởi động lại shop-chau.vn.", ""),
    ("baochau@example.vn", "shop-minh.vn", "Vui lòng khởi động lại website.", "Lỗi shop-minh.vn"),
    ("baochau@example.vn", "shop-chau.vn.example.org", "Vui lòng khởi động lại shop-chau.vn.example.org.", ""),
    ("minhanh@example.vn", "shop-chau.vn", "Kiểm tra giúp tôi shop-chau.vn có mở được không?", ""),
    ("minhanh@example.vn", "shop-minh.vn.example.org", "Kiểm tra giúp tôi shop-minh.vn.example.org có mở được không?", ""),
])
def test_requested_site_outside_account_waits_without_touching_hosting(db, sender, domain, body, subject):
    mp, inbox = _processor(db)
    query = "SELECT * FROM site_instances ORDER BY instance_id"
    before = db.store.connect().execute(query).fetchall()
    message = EmailMessage(msg_id="site-outside-account", sender=sender, body=body, subject=subject)
    inbox.enqueue(message)
    rec = mp.process_one(message)

    detail = f"Tên miền {domain} không thuộc tài khoản của Quý khách."
    assert rec.state == "waiting" and rec.grounded
    assert detail in rec.email and "có nhiều website" not in rec.email
    waits = db.store.build_case_view(rec.case_id).waits
    wait, = (w for w in waits if w["wait_reason"] == "customer_info")
    assert detail in wait["detail"]
    reply, = db.store.get_outbox(rec.case_id)
    assert detail in reply["body"]
    assert not db.store.get_receipts(rec.case_id)
    assert db.store.connect().execute(query).fetchall() == before


def test_no_site_specified_still_asks_customer_with_multiple_sites(db):
    mp, inbox = _processor(db)
    message = EmailMessage(msg_id="site-missing", sender="minhanh@example.vn",
                           body="Website không hoạt động, vui lòng khởi động lại."
                                "\nEmail liên hệ: contact@shop-chau.vn")
    inbox.enqueue(message)
    rec = mp.process_one(message)

    assert rec.state == "waiting" and rec.grounded
    assert "Tài khoản của Quý khách có nhiều website." in rec.email
    assert "không thuộc tài khoản" not in rec.email
    assert not db.store.get_receipts(rec.case_id)


def test_email_restore_waits_approval_then_verify_and_report(db):
    mp, inbox = _processor(db)
    msg = EmailMessage(msg_id="e2e-restore-1", sender="minhanh@example.vn",
                       subject="Khôi phục shop-minh.vn",
                       body="Vui lòng khôi phục dữ liệu cho shop-minh.vn từ bản sao lưu.")
    inbox.enqueue(msg)
    rec = mp.process_one(msg)
    assert rec.status == "processed"
    assert rec.state == "waiting"
    row = db.store.connect().execute(
        "SELECT wait_reason FROM tasks WHERE case_id=?"
        " AND handler='hosting.backup.restore'", (rec.case_id,)).fetchone()
    assert row["wait_reason"] == "approval"
    assert "đang chờ người có thẩm quyền phê duyệt" in rec.email
    assert "bkp-seed-h1" in rec.email
    # Approval E2E tiếp tục qua engine, không tạo lại plan.
    appr = db.store.connect().execute(
        "SELECT approval_id FROM approvals WHERE case_id=?", (rec.case_id,)
    ).fetchone()
    db.store.decide_approval(appr["approval_id"], "approved", "nv-web")
    ev = DomainEvent(event_id=new_id("evt"), source="web_approval",
                     external_event_id="e2e-restore-approval",
                     type="approval.decided", case_id=rec.case_id,
                     actor="nv-web", occurred_at=db.clock.now(),
                     payload={"approval_id": appr["approval_id"], "decision": "approved"})
    db.store.insert_event(ev)
    db.engine.resume_from_event(ev)
    db.engine.run_due(rec.case_id)
    v = db.store.connect().execute(
        "SELECT outputs FROM action_receipts WHERE case_id=?"
        " AND action_type='hosting.postcondition.verify' AND status='succeeded'",
        (rec.case_id,)).fetchone()
    assert v is not None
    assert json.loads(v["outputs"])["verdict"] == "SUCCESS"


@pytest.mark.parametrize(("history", "wrapped"), [
    ("valid", False), ("valid", True), ("missing", False),
    ("conflicting_id", False), ("unverified", False),
])
def test_restore_before_previous_request_is_resolved_from_history(db, monkeypatch, history, wrapped):
    db.settings.vps_backend = "localweb"
    mp, inbox = _processor(db)
    content = LocalSiteData(db.db_path)
    content.initialize()
    monkeypatch.setattr(LocalWebHostingBackend, "check_live",
                        lambda *_: {"live": True, "http_status": 200})
    monkeypatch.setattr(
        LocalWebHostingBackend, "check_content",
        lambda backend, instance: {
            "live": True, "http_status": 200,
            "content_sha256": content_hash(backend.site_data.current(instance["instance_id"])),
        },
    )

    if history != "missing":
        first_mail = EmailMessage(
            msg_id="first-restore", sender="minhanh@example.vn",
            body="Vui lòng khôi phục shop-minh.vn từ bản sao bkp-seed-h1.",
        )
        inbox.enqueue(first_mail)
        first = mp.process_one(first_mail)
        approval = db.store.connect().execute(
            "SELECT approval_id FROM approvals WHERE case_id=?", (first.case_id,)
        ).fetchone()[0]
        db.store.decide_approval(approval, "approved", "nv-web")
        event = DomainEvent(
            event_id=new_id("evt"), source="web_approval", external_event_id="first-restore-approval",
            type="approval.decided", case_id=first.case_id, occurred_at=db.clock.now(),
            payload={"approval_id": approval, "decision": "approved"},
        )
        db.store.insert_event(event)
        db.engine.resume_from_event(event)
        db.engine.run_due(first.case_id)
        assert content.current("INST-H1")["version"] == "V2"
        if history == "unverified":
            monkeypatch.setattr(LocalSiteData, "snapshot_info", lambda *_: None)

    request = ("Sau lần hỗ trợ vừa rồi, tôi thấy một số sản phẩm trên shop-minh.vn không còn "
               "hiển thị. Nhờ anh/chị đưa website về trạng thái ngay trước lần khôi phục đó.")
    if history == "conflicting_id":
        request += "\nMã bản sao: bkp-seed-h1."
    if wrapped:
        request = (
            "Chào anh chị, sau lần hỗ trợ vừa rồi, tôi thấy một số sản phẩm trên\r\n"
            "shop-minh.vn không còn hiển thị. Nhờ anh chị đưa website về trạng thái ngay\r\n"
            "trước lần khôi phục vừa rồi. Cảm ơn anh chị."
        )
    else:
        request += "\n> Email cũ: Đã khôi phục từ bản sao bkp-seed-h1 (V2)."
    message = EmailMessage(
        msg_id="restore-before-previous", sender="minhanh@example.vn", body=request,
    )
    inbox.enqueue(message)
    rec = mp.process_one(message)
    if wrapped:
        assert rec.goals == 1
        assert "vui lòng cho biết tên miền" not in rec.email.lower()
    row = db.store.connect().execute(
        "SELECT context FROM approvals WHERE case_id=? AND decision IS NULL", (rec.case_id,),
    ).fetchone()
    if history == "valid":
        target = json.loads(row["context"])
        assert target["backup_id"] == f"safety_{approval}"
        assert target["content_version"] == "V3"
        assert target["referenced_restore_case_id"] == first.case_id
        assert "chờ người có thẩm quyền phê duyệt" in rec.email
        assert content.current("INST-H1")["version"] == "V2"
    else:
        assert row is None
        assert any(w["wait_reason"] == "customer_info"
                   for w in db.store.build_case_view(rec.case_id).waits)
    assert not any(r["action_type"] == "hosting.backup.restore"
                   for r in db.store.get_receipts(rec.case_id))


def test_email_out_of_scope_creates_escalation(db):
    mp, inbox = _processor(db)
    msg = EmailMessage(msg_id="e2e-oot-1", sender="minhanh@example.vn",
                       subject="Yêu cầu hóa đơn",
                       body="Vui lòng xuất hóa đơn VAT cho giao dịch này.")
    inbox.enqueue(msg)
    rec = mp.process_one(msg)
    assert rec.status == "processed"
    esc = db.store.open_escalations(rec.case_id)
    assert any(r["reason_code"] == "OUT_OF_SCOPE" for r in esc)
    assert "ngoài phạm vi" in rec.email.lower()
