"""
3 MẢNH GMAIL (11/11) - OFFLINE, 0 token, 0 mạng:
  1) GmailAdapter.send_email (typed error khi thiếu cred / sai recipient)
  2) OutboxDispatcher (backend mock + ALLOWLIST GATE khi mode gmail)
  3) MailProcessor ghi draft -> outbox (dedup idempotent)

Bất biến liên quan:
- KHÔNG gửi thật khi chưa có allowlist (mode gmail + allowlist rỗng -> CHẶN).
- KHÔNG mark 'sent' khi backend lỗi -> 'failed' + last_error.
- Dedup outbox: UNIQUE(case, kind, hash) -> cùng nội dung không enqueue trùng.
"""
import pytest

from src.services.gmail_adapter import GmailAdapter, GmailError
from src.services.outbox_dispatcher import OutboxDispatcher
from src.services.inbox import MockInbox, EmailMessage


# ------------------------------------------------------- 1) send_email
def test_send_without_cred_raises_typed_error():
    a = GmailAdapter(None)
    with pytest.raises(GmailError) as e:
        a.send_email("x@example.vn", "s", "b")
    assert e.value.code == "NO_CRED"


def test_send_rejects_bad_recipient():
    a = GmailAdapter("tok")
    with pytest.raises(GmailError) as e:
        a.send_email("khong-phai-email", "s", "b")
    assert e.value.code == "BAD_RECIPIENT"


# --------------------------------------------------- 2) OutboxDispatcher
class _FakeBackend:
    def __init__(self, fail=False):
        self.sent = []
        self.fail = fail

    def send_email(self, to, subject, body, **kw):
        if self.fail:
            raise GmailError("GMAIL_API", "boom")
        self.sent.append((to, subject, body))
        return "gmail_msg_1"


def _mk(store, **kw):
    return OutboxDispatcher(store, **kw)


def test_mock_mode_does_not_send_but_marks_sim(store=None):
    db = _tmp_db()
    store = db.store
    db.store.enqueue_outbox("ob1", "case1", "a@example.vn", "S", "B",
                            "reply", "h1")
    backend = _FakeBackend()
    d = _mk(store, backend=backend, mode="mock")
    res = d.dispatch_case("case1")
    assert res["sent_sim"] == 1 and res["sent"] == 0
    assert backend.sent == []          # mock KHÔNG gửi thật
    row = store.get_outbox("case1")[0]
    assert row["status"] == "sent-sim"


def test_gmail_mode_without_allowlist_is_blocked():
    db = _tmp_db()
    store = db.store
    store.enqueue_outbox("ob2", "case2", "a@example.vn", "S", "B",
                         "reply", "h2")
    backend = _FakeBackend()
    d = _mk(store, backend=backend, mode="gmail", allowlist=[])
    res = d.dispatch_case("case2")
    assert res["blocked"] == 1 and res["sent"] == 0
    assert backend.sent == []          # KHÔNG gửi thật khi thiếu allowlist
    assert "allowlist" in (store.get_outbox("case2")[0]["last_error"] or "").lower()


def test_gmail_mode_outside_allowlist_is_blocked():
    db = _tmp_db()
    store = db.store
    store.enqueue_outbox("ob3", "case3", "khach@khac.vn", "S", "B",
                         "reply", "h3")
    backend = _FakeBackend()
    d = _mk(store, backend=backend, mode="gmail",
            allowlist=["khach@duocphep.vn"])
    res = d.dispatch_case("case3")
    assert res["blocked"] == 1
    assert backend.sent == []


def test_gmail_mode_inside_allowlist_sends_and_marks_sent():
    db = _tmp_db()
    store = db.store
    store.enqueue_outbox("ob4", "case4", "khach@duocphep.vn", "S", "B",
                         "reply", "h4")
    backend = _FakeBackend()
    d = _mk(store, backend=backend, mode="gmail",
            allowlist=["khach@duocphep.vn"])
    res = d.dispatch_case("case4")
    assert res["sent"] == 1
    assert len(backend.sent) == 1
    assert store.get_outbox("case4")[0]["status"] == "sent"


def test_backend_failure_marks_failed_not_sent():
    db = _tmp_db()
    store = db.store
    store.enqueue_outbox("ob5", "case5", "khach@duocphep.vn", "S", "B",
                         "reply", "h5")
    backend = _FakeBackend(fail=True)
    d = _mk(store, backend=backend, mode="gmail",
            allowlist=["khach@duocphep.vn"])
    res = d.dispatch_case("case5")
    assert res["failed"] == 1 and res["sent"] == 0
    row = store.get_outbox("case5")[0]
    assert row["status"] == "failed"
    assert "boom" in (row["last_error"] or "")


def test_dispatch_is_idempotent_no_resend():
    db = _tmp_db()
    store = db.store
    store.enqueue_outbox("ob6", "case6", "k@d.vn", "S", "B", "reply", "h6")
    backend = _FakeBackend()
    d = _mk(store, backend=backend, mode="gmail", allowlist=["k@d.vn"])
    d.dispatch_case("case6")
    res2 = d.dispatch_case("case6")
    assert res2["sent"] == 0           # đã sent -> không gửi lại
    assert len(backend.sent) == 1


def test_outcome_hash_is_stable_and_distinct():
    a = OutboxDispatcher.outcome_hash("c1", 0, "reply", "body")
    b = OutboxDispatcher.outcome_hash("c1", 0, "reply", "body")
    c = OutboxDispatcher.outcome_hash("c1", 1, "reply", "body")
    assert a == b and a != c


# ------------------------------------------------------- 3) MailProcessor
def test_mail_processor_writes_draft_to_outbox():
    db = _tmp_db()
    inbox = MockInbox([EmailMessage("m1", "kh1@example.vn",
                                    "webAA.vn khong chay, khong hoat dong")])
    from src.services.mail_pipeline import MailProcessor
    mp = MailProcessor(db.store, db.engine, inbox)
    rec = mp.process_one(inbox.list_unread()[0])
    if rec.status == "processed":
        rows = db.store.get_outbox(rec.case_id)
        assert len(rows) == 1
        assert rows[0]["status"] == "pending"
        assert rows[0]["recipient"] == "kh1@example.vn"
        assert rows[0]["body"]
    else:
        # (17/11) khách mới hỏi hỗ trợ (không mua) -> new_customer_support
        # (có outbox hướng dẫn); no_goal -> có outbox OOT;
        # unknown_sender (sentinel cũ) -> không có outbox.
        assert rec.status in ("unknown_sender", "no_goal",
                              "new_customer_support")
        if rec.status == "unknown_sender":
            assert rec.outbox_id is None
        else:
            assert rec.outbox_id is not None


# ------------------------------------------------------- helper
def _tmp_db():
    import tempfile
    from pathlib import Path
    from src.config import Settings
    from src.clock import Clock
    from src.seed import seed
    from src.storage.sqlite_store import SQLiteStore
    from src.workflows.engine import OrchestrationEngine
    tmp = tempfile.TemporaryDirectory(prefix="gmail_test_")
    path = Path(tmp.name) / "t.db"
    clock = Clock(mode="fixed", fixed_now="2026-11-05T00:00:00Z")
    st = Settings(db_path=path, clock_mode="fixed", llm_provider="fake",
                  draft_mode="template",
                  reranker_mode="weighted", environment="simulation")
    store = SQLiteStore(path, clock)
    store.migrate()
    seed(store, now=clock.now())
    engine = OrchestrationEngine(store, clock, st)

    class _DB:
        pass
    db = _DB()
    db.store, db.engine, db._tmp = store, engine, tmp
    return db


# ------------------------------------------------- gmail_oauth (offline)
def test_pick_port_installed_is_random(web_server=None):
    import importlib
    m = importlib.import_module("scripts.gmail_oauth")
    conf_installed = {"installed": {"client_id": "x"}}
    conf_web = {"web": {"client_id": "y"}}
    assert m.pick_port(conf_installed, -1) == 0     # desktop: port ngẫu nhiên
    assert m.pick_port(conf_web, -1) == 8085        # web: cổng cố định
    assert m.pick_port(conf_web, 9000) == 9000      # --port ghi đè
    assert m.pick_port(conf_installed, 9000) == 9000


def test_redirect_uri_for_web_matches_console():
    """Lỗi 11/11: thư viện mặc định dựng 'http://localhost:8085/' (KHONG co
    /oauth2/callback) -> lệch console -> 400 redirect_uri_mismatch."""
    import importlib
    m = importlib.import_module("scripts.gmail_oauth")
    web = m.redirect_uri_for({"web": {}}, 8085)
    assert web == "http://localhost:8085/oauth2/callback"
    assert m.redirect_uri_for({"installed": {}}, 0) == ""   # desktop: mặc định
    assert m.redirect_uri_for({"web": {}}, 8085, "http://x/y") == "http://x/y"


def test_reread_same_inbound_email_not_resent():
    """(15/11) Dedup theo EMAIL NGUON: mark_processed sot -> a email
    INBOUND GOC (inbound_msg_id giong) bi list lai va re-enqueue (case
    moi) -> 'skipped-dup', KHONG gui lai."""
    db = _tmp_db()
    store = db.store
    store.enqueue_outbox("oA", "caseA", "kh@d.vn", "S", "noi dung X",
                         "reply", "hA", inbound_msg_id="in-1")
    backend = _FakeBackend()
    d = _mk(store, backend=backend, mode="gmail", allowlist=["kh@d.vn"])
    d.dispatch_case("caseA")
    assert len(backend.sent) == 1
    store.enqueue_outbox("oB", "caseB", "kh@d.vn", "S", "noi dung X",
                         "reply", "hB", inbound_msg_id="in-1")   # a email gOC
    res = d.dispatch_case("caseB")
    assert res["skipped_dup"] == 1
    assert len(backend.sent) == 1
    assert store.get_outbox("caseB")[0]["status"] == "skipped-dup"


def test_new_customer_email_same_body_still_replied():
    """(15/11) EMAIL KHACH MOI (msg_id khaC) ma phan hoi cung noi dung
    (chung chan doan 99.2/60/50GB/Pro) -> phai duoc GUI (mo i email
    khach moi deu nhan phan hoi)."""
    db = _tmp_db()
    store = db.store
    store.enqueue_outbox("oA", "caseA", "kh@d.vn", "S", "noi dung X",
                         "reply", "hA", inbound_msg_id="in-1")
    backend = _FakeBackend()
    d = _mk(store, backend=backend, mode="gmail", allowlist=["kh@d.vn"])
    d.dispatch_case("caseA")
    store.enqueue_outbox("oB", "caseB", "kh@d.vn", "S", "noi dung X",
                         "reply", "hB", inbound_msg_id="in-2")   # email MOI
    res = d.dispatch_case("caseB")
    assert res["sent"] == 1
    assert len(backend.sent) == 2       # CUA email khaC -> 2 lan GUI
    assert store.get_outbox("caseB")[0]["status"] == "sent"


def test_row_without_inbound_id_not_content_dedup_across_cases():
    """(27/11) Khong co inbound_msg_id -> CHUNG guard noi dung toan cuc
    (email 'result' cua case khaC cung template -> bi chan SAI, nhu bug
    case_af8f). Dedup chi theo (inbound_msg_id, kind); trong case con
    UNIQUE(case, kind, outcome_hash) khi ghi outbox."""
    db = _tmp_db()
    store = db.store
    store.enqueue_outbox("oA", "caseA", "kh@d.vn", "S", "noi dung X",
                         "result", "hA")
    backend = _FakeBackend()
    d = _mk(store, backend=backend, mode="gmail", allowlist=["kh@d.vn"])
    d.dispatch_case("caseA")
    store.enqueue_outbox("oB", "caseB", "kh@d.vn", "S", "noi dung X",
                         "result", "hB")
    res = d.dispatch_case("caseB")
    assert res["sent"] == 1          # case khaC -> duoc gui
    assert len(backend.sent) == 2


# ------------------------------------------------- 4) marker X-Datn-AutoReply (14/11)
# Chong "cho": he thong + khach dung CUNG mot inbox -> email he thong gui
# nam trong inbox -> phai co marker (header) de list_unread LOI bi khi doc lai.
# Test OFFLINE bang fake client (0 mang, 0 token).

import base64 as _b64b


class _Res:
    """Giả response execute() (trả dict, co phuong thuc execute())."""
    def __init__(self, d): self._d = d
    def execute(self): return self._d


class _FakeGmailClient:
    """Mock googleapiclient: messages().list/get/send. Msg = dict co
    headers (list dict name/value), body, marker (co header AutoReply)."""

    def __init__(self, msgs, captured):
        self._msgs = msgs
        self._cap = captured

    def users(self):
        return self

    def messages(self):
        return self

    def list(self, **kw):
        return _Res({"messages": [{"id": m["id"]} for m in self._msgs]})

    def get(self, **kw):
        m = next(x for x in self._msgs if x["id"] == kw["id"])
        if kw.get("format") == "metadata":
            want = kw.get("metadataHeaders") or []
            return _Res({"payload": {"headers": [h for h in m["headers"]
                                                  if h["name"] in want]}})
        return _Res({"payload": {"headers": m["headers"], "mimeType": "text/plain",
                                  "body": {"mimeType": "text/plain",
                                            "data": _b64b.urlsafe_b64encode(
                                                m["body"].encode()).decode()}},
                     "internalDate": "0"})

    def send(self, **kw):
        self._cap.append(kw.get("body", {}).get("raw", ""))
        return _Res({"id": "sent_1"})


def test_send_email_includes_autoreply_marker():
    """Email he thong gui PHAI mang header X-Datn-AutoReply (de lan doc
    lai bi loi - chong 'cho')."""
    cap = []
    a = GmailAdapter("tok")
    a._client = _FakeGmailClient([], cap)
    a.send_email("kh@d.vn", "s", "b")
    raw = _b64b.urlsafe_b64decode(cap[0].encode()).decode()
    assert "X-Datn-AutoReply: 1" in raw


def test_list_unread_skips_system_autoreplies():
    """Email co marker (he thong da gui) phai BOP khi doc inbox - chi
    email khach that duoc tra ve."""
    msgs = [
        {"id": "m1",
         "headers": [{"name": "From", "value": "kh@d.vn"},
                     {"name": "Subject", "value": "S"}],
         "body": "email khach thuc"},
        {"id": "m2",
         "headers": [{"name": "From", "value": "he thong <sys@d.vn>"},
                     {"name": "Subject", "value": "T"},
                     {"name": "X-Datn-AutoReply", "value": "1"}],
         "body": "email do he thong gui (can bi loi)"},
        {"id": "m3",
         "headers": [{"name": "From", "value": "sys<d.vn>"},
                     {"name": "Subject",
                      "value": "Tra loi yeu cau case_abc123"}],
         "body": "email OOT legacy (khong co marker, bi loi qua subject)"},
    ]
    cap = []
    a = GmailAdapter("tok")
    a._client = _FakeGmailClient(msgs, cap)
    out = a.list_unread(max_results=10)
    assert [m.msg_id for m in out] == ["m1"]     # m2 (marker) + m3 (legacy) bi bo
    assert out[0].body == "email khach thuc"
    assert out[0].sender == "kh@d.vn"
