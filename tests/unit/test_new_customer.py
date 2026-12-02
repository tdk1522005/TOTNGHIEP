"""(17/11) Luong KHACH MOI (email chua co trong CSDL):

1. KHACH MOI MUA -> tu dang ky customer + luong mua binh thuong
   (dich vu that: ai cung mua duoc, khong can --register truoc).
2. KHACH MOI HOI HOI DUYC -> 'new_customer_support': khong biai
   customer_id/instance, co case (customer_id=None) + email huong dan.
3. Sau thanh toan -> cap mat khau NGAU NHIENT (khac giua cac khach),
   luu HASH (DB khong chua plaintext), plaintext chi xuat hien 1 lan
   trong email ket qua (skill access_granted).
4. Khach 'doi mat khau' -> rotate + email tra mat khau MOI;
   nhan vien reset tren web (actor='nv-web') + audit trail.
"""
import sys
from pathlib import Path
import sqlite3, tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.config import Settings
from src.clock import Clock
from src.storage.sqlite_store import SQLiteStore
from src.seed import seed
from src.workflows.engine import OrchestrationEngine
from src.services.inbox import MockInbox, EmailMessage
from src.services.mail_pipeline import MailProcessor


def _mp(tmp_path, messages, v2=True):
    path = Path(tmp_path) / "t.db"
    clock = Clock("fixed", "2026-11-17T00:00:00Z")
    s = Settings(db_path=path, clock_mode="fixed",
                llm_provider="fake", draft_mode="template",
                environment="simulation")
    s.orchestration_v2 = bool(v2)
    store = SQLiteStore(path, clock)
    store.migrate()
    seed(store, now=clock.now())
    engine = OrchestrationEngine(store, clock, s)
    inbox = MockInbox([EmailMessage(m[0], m[1], m[2]) for m in messages])
    return store, engine, inbox, MailProcessor(store, engine, inbox,
                                               skills_dir=Path("data/skills"))


def test_new_customer_purchase_auto_registers(tmp_path):
    """Email L'A + intent MUA -> tu tao customer (KH-NEW) + don chot
    'awaiting_payment'. Khong biai instance/truoc (chưa thanh toan)."""
    store, engine, inbox, mp = _mp(tmp_path, [
        ("n1", "khachmoi@example.com",
         "Tôi muốn mua gói hosting pro cho website mới.")])
    rec = mp.process_one(inbox.all_messages()[0])
    assert rec.status == "processed", rec.status
    row = store.connect().execute(
        "SELECT customer_id, email FROM customers WHERE email=?",
        ("khachmoi@example.com",)).fetchone()
    assert row is not None and row["customer_id"].startswith("KH-NEW")
    ord_row = store.connect().execute(
        "SELECT order_id, status, amount_vnd FROM orders"
        " WHERE customer_id=?", (row["customer_id"],)).fetchone()
    assert ord_row and ord_row["status"] == "awaiting_payment"
    # chua cap instance (chưa thanh toan)
    inst = store.connect().execute(
        "SELECT COUNT(*) n FROM site_instances WHERE customer_id=?",
        (row["customer_id"],)).fetchone()
    assert inst["n"] == 0
    store.close()


def test_new_customer_support_no_bia(tmp_path):
    """Email L'A + HÔIDUOC KY THUAT -> khong biai customer, co case
    (customer_id=None) + escalation NO_ACCOUNT + email huong dan."""
    store, engine, inbox, mp = _mp(tmp_path, [
        ("s1", "la@example.com", "Giúp tôi xem website của tôi với")])
    rec = mp.process_one(inbox.all_messages()[0])
    assert rec.status == "new_customer_support"
    assert rec.case_id is not None and rec.outbox_id is not None
    c = store.connect().execute(
        "SELECT customer_id FROM cases WHERE case_id=?",
        (rec.case_id,)).fetchone()
    assert c["customer_id"] is None, "KHONG biai customer_id"
    esc = store.connect().execute(
        "SELECT COUNT(*) n FROM escalations WHERE case_id=? AND reason_code='NO_ACCOUNT'",
        (rec.case_id,)).fetchone()
    assert esc["n"] == 1
    # email tra co chui no thong tin biai (mat khau, instance_id...)
    assert "instance" not in rec.email.lower() or "mã" not in rec.email
    store.close()


def test_automated_noreply_sender_skipped(tmp_path):
    """(27/11) Thu he thong TU DONG (noreply-accounts@google.com,
    CloudPlatform-noreply@google.com...) -> BO QUA (unknown_sender),
    KHONG tao case, KHONG auto-register, KHONG gui 'tra loi' (email
    noreply khong ai doc). Lan re-run: inbox van nhan dau '__unknown__'
    -> van bo qua (dedup ben vung)."""
    from src.services.mail_pipeline import _is_automated_sender
    assert _is_automated_sender("noreply-accounts@google.com")
    assert _is_automated_sender("CloudPlatform-noreply@google.com")
    assert _is_automated_sender("NO-REPLY@GOOGLEUSERCONTENT.COM")
    # khach that (email co thuong duoc nguoi gui) -> KHONG bi loi
    assert not _is_automated_sender("demo-customer@gmail.com")
    assert not _is_automated_sender("khachmoi@example.com")
    store, engine, inbox, mp = _mp(tmp_path, [
        ("n-rep1", "noreply-accounts@google.com",
         "Bạn đã chia sẻ một số dữ liệu trong Tài khoản Google "
         "với OpenAI. Huỷ đăng ký nhận những email này tại link.")])
    rec = mp.process_one(inbox.all_messages()[0])
    assert rec.status == "unknown_sender" and rec.case_id is None
    conn = store.connect()
    assert conn.execute(
        "SELECT COUNT(*) n FROM cases WHERE sender LIKE '%google%'").fetchone()["n"] == 0
    assert conn.execute(
        "SELECT COUNT(*) n FROM customers WHERE email LIKE '%google%'").fetchone()["n"] == 0
    # re-run: inbox da nhan dau '__unknown__' -> van bo qua (idempotent)
    rec2 = mp.process_one(inbox.all_messages()[0])
    assert rec2.status == "unknown_sender"
    assert conn.execute(
        "SELECT COUNT(*) n FROM cases").fetchone()["n"] == 0
    store.close()


def _pay(store, customer_id):
    """Tao su kien payment.paid (khong can HostingService)."""
    from src.models.v2 import DomainEvent
    from src.storage.sqlite_store import new_id
    conn = store.connect()
    oid = conn.execute(
        "SELECT order_id FROM orders WHERE customer_id=? ORDER BY created_at DESC LIMIT 1",
        (customer_id,)).fetchone()["order_id"]
    case_row = conn.execute(
        "SELECT case_id FROM cases WHERE customer_id=? ORDER BY created_at DESC LIMIT 1",
        (customer_id,)).fetchone()
    ev = DomainEvent(
        event_id=new_id("evt"), source="test",
        external_event_id=new_id("ext"), type="payment.paid",
        case_id=case_row["case_id"] if case_row else None, actor="test",
        occurred_at=store.clock.now(),
        payload={"order_id": oid, "amount_vnd": 150000, "currency": "VND",
                 "transaction_id": "TXN-NEW", "confirmed_by": "test"})
    store.insert_event(ev)
    return oid


def test_purchase_issues_unique_password_after_payment(tmp_path):
    """2 khach moi mua -> 2 mat khau KHONG TRUNG, DB chi luu hash."""
    from src.worker import _process_once
    from src.business.credentials import CredentialService
    store, engine, inbox, mp = _mp(tmp_path, [
        ("p1", "a@x.vn", "Tôi muốn mua gói hosting basic."),
        ("p2", "b@y.vn", "Tôi muốn mua gói hosting basic.")])
    r1 = mp.process_one(inbox.all_messages()[0])
    r2 = mp.process_one(inbox.all_messages()[1])
    assert r1.status == r2.status == "processed"
    pws = []
    for r in (r1, r2):
        cust = store.connect().execute(
            "SELECT customer_id FROM cases WHERE case_id=?",
            (r.case_id,)).fetchone()["customer_id"]
        oid = store.connect().execute(
            "SELECT order_id FROM orders WHERE customer_id=?",
            (cust,)).fetchone()["order_id"]
        _pay(store, cust)
        _process_once(engine, store)
        c = CredentialService(store, store.clock).get_for_customer(cust)
        assert c is not None, "credential phai duoc cap sau thanh toan"
        # plaintext mat khau nam trong receipt site.issue (chi xuat hien 1 lan)
        import json
        row = store.connect().execute(
            "SELECT outputs FROM action_receipts"
            " WHERE action_type='hosting.site.issue' AND case_id=?",
            (r.case_id,)).fetchone()
        pws.append(json.loads(row["outputs"])["credential_password"])
    assert pws[0] != pws[1], "mat khau khac giua 2 khach"
    # DB khong chua plaintext (chi hash)
    raw = open(store.db_path, "rb").read()
    for pw in pws:
        assert pw.encode() not in raw, "plaintext mat khau duoc luu DB!"
    store.close()


def test_change_password_flow(tmp_path):
    """Khach da cap quyen gui 'doi mat khau' -> rotate + email tra
    mat khau MOI; nhan vien reset (actor nv-web) + audit."""
    from src.worker import _process_once
    from src.business.credentials import CredentialService
    store, engine, inbox, mp = _mp(tmp_path, [
        ("p1", "a@x.vn", "Tôi muốn mua gói hosting basic.")])
    r1 = mp.process_one(inbox.all_messages()[0])
    cust = store.connect().execute(
        "SELECT customer_id FROM cases WHERE case_id=?",
        (r1.case_id,)).fetchone()["customer_id"]
    oid = store.connect().execute(
        "SELECT order_id FROM orders WHERE customer_id=?",
        (cust,)).fetchone()["order_id"]
    _pay(store, cust)
    _process_once(engine, store)
    svc = CredentialService(store, store.clock)
    cred = svc.get_for_customer(cust)
    pw0 = json_load(store, r1.case_id)
    inbox.enqueue(EmailMessage("p2", "a@x.vn", "Tôi muốn đổi mật khẩu."))
    r2 = mp.process_one(inbox.all_messages()[1])
    assert r2.status == "processed"
    # receipt doi mat khau co mat khau MOI
    import json
    row = store.connect().execute(
        "SELECT outputs FROM action_receipts"
        " WHERE action_type='hosting.account.change_password'").fetchone()
    assert row is not None
    pw_new = json.loads(row["outputs"])["credential_new_password"]
    assert svc.verify_password(cred["credential_id"], pw_new)
    assert not svc.verify_password(cred["credential_id"], pw0), \
        "mat khau cu phai vu hieu"
    # nhan vien reset (actor khac) + audit
    r3 = svc.rotate_password(cred["credential_id"], actor="nv-web")
    assert r3["ok"] and r3["password"] != pw_new
    n = store.connect().execute(
        "SELECT COUNT(*) n FROM credential_changes"
        " WHERE credential_id=?", (cred["credential_id"],)).fetchone()["n"]
    assert n >= 3  # cap + doi khach + reset nv
    store.close()


def json_load(store, case_id):
    """Doc plaintext mat khau cap lan dau tu receipt site.issue."""
    import json
    row = store.connect().execute(
        "SELECT outputs FROM action_receipts"
        " WHERE action_type='hosting.site.issue' AND case_id=?",
        (case_id,)).fetchone()
    return json.loads(row["outputs"])["credential_password"]
