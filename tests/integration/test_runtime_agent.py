"""Test CHỐNG agent runtime (closed-loop qua MockInbox, offline, 0 mạng).

Chứng minh: email vào -> case + reply; sau SLA -> worker tự re-arm ->
hậu kiểm SUCCESS -> email KẾT QUẢ vào outbox (đúng 1 lần, idempotent).
Đây là hành vi 'agent điều phối thật' (src/runtime/agent.py) khi chạy
với inbox Gmail thật + clock system.
"""
import json
from pathlib import Path

import pytest

from src.business.vps_backend import LocalWebHostingBackend
from src.clock import Clock
from src.config import Settings
from src.runtime import agent as agent_module
from src.runtime.agent import OrchestrationAgent, _apply_register
from src.seed import seed
from src.seed_hosting import seed_hosting
from src.services.inbox import EmailMessage, MockInbox
from src.services.jev_multi import MultiIntentResult
from src.services.providers.base import GenerationResult
from src.storage.sqlite_store import SQLiteStore


def test_gmail_cli_enforces_required_models_despite_old_environment(monkeypatch, tmp_path):
    for name, value in {
        "DATN_JEV_ENABLED": "0", "DATN_JEV_MULTI_ENABLED": "0",
        "DATN_RERANKER_MODE": "weighted", "DATN_LLM_PROVIDER": "fake",
        "DATN_LLM_MODEL": "old-model", "DATN_DRAFT_MODE": "template",
    }.items():
        monkeypatch.setenv(name, value)
    checked = []
    monkeypatch.setattr(agent_module, "_check_gmail_models", checked.append)
    db = tmp_path / "unused" / "gmail.db"
    assert agent_module.main(["--mode", "gmail", "--check-models", "--db", str(db)]) == 0

    settings, = checked
    assert settings.jev_enabled and settings.jev_multi_enabled and settings.require_jev_routing
    assert settings.reranker_mode == "jev"
    assert (settings.llm_provider, settings.llm_model, settings.draft_mode) == (
        "ollama", "qwen2.5:3b", "llm")
    assert not db.parent.exists()


def test_gmail_cli_refuses_missing_key_before_opening_db(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(agent_module, "Settings", lambda **fields: Settings(jev_api_key=None, **fields))
    db = tmp_path / "unused" / "gmail.db"
    with pytest.raises(SystemExit) as error:
        agent_module.main(["--mode", "gmail", "--db", str(db)])
    assert error.value.code == 2
    assert "TYPESAFE_API_KEY" in capsys.readouterr().err
    assert not db.parent.exists()


def test_model_check_reports_fallbacks_without_marking_case_passed():
    qwen = {"model": "qwen2.5:3b", "provider": "ollama", "actual_arm": "llm"}
    trace = {"intent_multi": {"available": True, "branch_failures": {}},
             "retrieval": [{"rerank": {"actual_arm": "jev"}}]}
    assert agent_module._gmail_model_check(qwen, trace)["status"] == "pass"

    trace["intent_multi"]["branch_failures"] = {"B": "API:TimeoutError"}
    trace["retrieval"].append({"rerank": {"actual_arm": "weighted"}})
    fallback = {**qwen, "actual_arm": "template"}
    assert agent_module._gmail_model_check(fallback, trace) == {
        "status": "fail", "failed_components": ["jev_multi_intent", "jev_score", "qwen_draft"]}
    assert agent_module._gmail_model_check(fallback)["failed_components"] == ["qwen_draft"]


def _env(tmp_path, register=None, v2=True):
    db = tmp_path / "agent.db"
    settings = Settings(db_path=db, clock_mode="fixed",
                        fixed_now="2026-11-05T00:00:00Z",
                        llm_provider="fake", draft_mode="template",
                        email_backend="mock", environment="simulation")
    settings.orchestration_v2 = v2
    clock = Clock(mode="fixed", fixed_now="2026-11-05T00:00:00Z")
    store = SQLiteStore(db, clock)
    store.migrate()
    seed(store, now=clock.now())
    seed_hosting(store, now=clock.now())
    if register:
        _apply_register(store, clock, register)
    store.close()
    return settings


def test_agent_persists_model_failure_for_both_emails(tmp_path, capsys):
    settings = _env(tmp_path)
    settings.email_backend = "gmail"
    settings.jev_enabled = False
    settings.reranker_mode = "weighted"
    settings.embedding_provider = "hash"
    inbox = MockInbox([EmailMessage("model-fallback", "minhanh@example.vn",
                                    "Gói Hosting Pro giá bao nhiêu?")])
    agent = OrchestrationAgent(settings, inbox, skills_dir=Path("data/skills"))
    try:
        assert agent.tick()["results"] == 1
        case = agent.store.get_case(inbox.case_for("model-fallback"))
        metadata = json.loads(case["metadata"])
        assert case["processing_state"] == "completed"
        assert metadata["model_check_reply"]["status"] == "fail"
        assert metadata["model_check_result"]["failed_components"] == ["qwen_draft"]
        assert "reply: FAIL" in capsys.readouterr().out
    finally:
        agent.stop()


def test_active_site_sends_one_verified_result_from_qwen(tmp_path):
    class DraftModel:
        name = "ollama"
        model = "qwen2.5:3b"

        def generate_structured(self, messages, response_schema, *, request_id):
            return GenerationResult(parsed_data={
                "courtesy": response_schema["properties"]["courtesy"]["enum"][0],
                "position": "before",
            })

    settings = _env(tmp_path)
    settings.email_backend = "gmail"
    settings.draft_mode = "llm"
    settings.jev_enabled = False
    settings.embedding_provider = "hash"
    inbox = MockInbox([EmailMessage("active-site", "minhanh@example.vn",
                                    "Nhờ hỗ trợ kiểm tra giúp website shop-minh.vn.")])
    agent = OrchestrationAgent(settings, inbox, skills_dir=Path("data/skills"))
    agent.mp.draft_llm = DraftModel()
    try:
        assert agent.tick()["results"] == 1
        case_id = inbox.case_for("active-site")
        emails = {row["notification_kind"]: row["body"] for row in agent.store.get_outbox(case_id)}
        assert set(emails) == {"result"}
        assert "Website shop-minh.vn đang hoạt động bình thường" in emails["result"]
        assert "không truy cập được" not in emails["result"]
        metadata = json.loads(agent.store.get_case(case_id)["metadata"])
        assert metadata["jev_kb_trace"]["draft"]["actual_arm"] == "llm"
        assert metadata["result_draft"]["actual_arm"] == "llm"
        assert metadata["model_check_result"]["failed_components"] == ["jev_multi_intent", "jev_score"]
        assert agent.tick()["results"] == 0
        assert len(agent.store.get_outbox(case_id)) == 1
    finally:
        agent.stop()


@pytest.mark.parametrize(("quote", "expected"), [
    ("gói Hosting Pro\r\ngiá bao nhiêu?\r\n", "Hosting Pro (450,000 đồng/tháng)"),
    ("gói hosting giá bao nhiêu?", "vui lòng cho biết tên gói"),
])
def test_agent_sends_one_result_for_completed_support_and_price_question(tmp_path, quote, expected):
    class MultiModel:
        def branch_ab(self, text, *, request_id):
            return MultiIntentResult(available=True, branch="AB", requests=2,
                                     intents=["tech_support", "order_purchase"])

    settings = _env(tmp_path)
    settings.jev_enabled = False
    settings.embedding_provider = "hash"
    settings.reranker_mode = "weighted"
    inbox = MockInbox([EmailMessage("support-and-price", "minhanh@example.vn",
                                    "Chào anh chị, website shop-minh.vn đang lỗi cần hỗ trợ và " + quote)])
    agent = OrchestrationAgent(settings, inbox, skills_dir=Path("data/skills"))
    agent.mp.jev_enabled = True
    agent.mp.jev_multi = MultiModel()
    try:
        assert agent.tick()["sent"] == 1
        case_id = inbox.case_for("support-and-price")
        assert agent.tick()["sent"] == 0
        mail, = agent.store.get_outbox(case_id)
        assert mail["notification_kind"] == "result"
        assert "Website shop-minh.vn đang hoạt động bình thường" in mail["body"]
        assert expected in mail["body"]
        assert agent.store.connect().execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0
    finally:
        agent.stop()


@pytest.mark.parametrize("mixed_request", [False, True])
def test_agent_closed_loop_restart_result_email(tmp_path, mixed_request):
    settings = _env(tmp_path, register=["minh@example.vn:restart-closed-loop.vn:down"])
    request = "Website restart-closed-loop.vn đang không chạy, vui lòng khởi động lại."
    if mixed_request:
        request += (" Ngoài ra cho tôi hỏi giá gói Hosting Pro."
                    " Tiện thể, vui lòng gửi lại hóa đơn VAT đã\r\nphát hành.")
    inbox = MockInbox([EmailMessage(
        "m1", "minh@example.vn", request, subject="[K] sự cố")])
    agent = OrchestrationAgent(settings, inbox, skills_dir=Path("data/skills"))
    out1 = agent.tick()
    assert out1["ingested"] == 1 and out1["sent"] == 1
    # Chưa kết quả (case đang chờ SLA)
    cid = inbox.case_for("m1")
    reply, = agent.store.get_outbox(cid)
    assert reply["notification_kind"] == "reply"

    # Vượt SLA -> tick tiếp: worker re-arm + hậu kiểm + email kết quả
    agent.clock.advance(6 * 60)
    out2 = agent.tick()
    assert out2["traces"] >= 1 and out2["results"] == 1
    expected_state = "partial" if mixed_request else "completed"
    assert agent.store.get_case(cid)["processing_state"] == expected_state
    assert agent.store.build_case_view(cid).processing_state.value == expected_state

    rows = agent.store.get_outbox(cid)
    results = [r for r in rows if r["notification_kind"] == "result"]
    assert len(results) == 1, "chỉ đúng 1 email kết quả (idempotent)"
    body = results[0]["body"]
    assert "đang hoạt động bình thường" in body
    assert "SUCCESS" not in body and "active" not in body
    if mixed_request:
        for mail_body in (reply["body"], body):
            assert "Hosting Pro (450,000 đồng/tháng)" in mail_body
            assert "Yêu cầu về hóa đơn VAT của Quý khách nằm ngoài phạm vi hỗ trợ tự động." in mail_body
        escalation, = agent.store.open_escalations(cid)
        assert escalation["reason_code"] == "OUT_OF_SCOPE"
    assert agent.store.connect().execute(
        "SELECT status FROM site_instances WHERE domain='restart-closed-loop.vn'"
    ).fetchone()["status"] == "active"

    # Tick nữa: KHÔNG tạo thêm email kết quả (idempotent UNIQUE)
    out3 = agent.tick()
    assert out3["results"] == 0
    rows = agent.store.get_outbox(cid)
    assert sum(1 for r in rows if r["notification_kind"] == "result") == 1
    agent.stop()


def test_agent_sends_only_result_when_restart_finishes_before_dispatch(tmp_path, monkeypatch):
    settings = _env(tmp_path, register=["minh@example.vn:fast-restart.vn:down"])
    msg = EmailMessage(
        "fast-restart", "minh@example.vn",
        "Website fast-restart.vn đang không chạy, vui lòng khởi động lại."
        " Ngoài ra cho tôi hỏi giá gói Hosting VPS."
        " Tiện thể gửi lại hóa đơn VAT đã phát hành.",
    )
    inbox = MockInbox([msg])
    agent = OrchestrationAgent(settings, inbox, skills_dir=Path("data/skills"))
    process_one = agent.mp.process_one

    def process_and_finish_before_dispatch(message):
        record = process_one(message)
        assert record.state == "waiting"
        agent.clock.advance(6 * 60)
        return record

    monkeypatch.setattr(agent.mp, "process_one", process_and_finish_before_dispatch)
    try:
        tick = agent.tick()
        assert tick["results"] == tick["sent"] == 1
        case_id = inbox.case_for(msg.msg_id)
        result, = agent.store.get_outbox(case_id)
        assert result["notification_kind"] == "result"
        assert result["inbound_msg_id"] == msg.msg_id
        assert result["status"] == "sent-sim"
        assert "đang hoạt động bình thường" in result["body"]
        assert "Hosting VPS (3,500,000 đồng/tháng)" in result["body"]
        assert "Yêu cầu về hóa đơn VAT" in result["body"]
        assert agent.store.get_case(case_id)["processing_state"] == "partial"
        assert agent.tick()["sent"] == 0
    finally:
        agent.stop()


@pytest.mark.parametrize("http_status", [200, 503])
def test_restart_cooldown_result_reports_observed_website_status(tmp_path, monkeypatch, http_status):
    settings = _env(tmp_path, register=["minh@example.vn:cooldown.vn:active"])
    settings.vps_backend = "localweb"
    monkeypatch.setattr(LocalWebHostingBackend, "check_live", lambda *_: {
        "live": http_status == 200, "http_status": http_status,
    })
    msg = EmailMessage(
        "restart-cooldown", "minh@example.vn",
        "Website cooldown.vn cần được khởi động lại, vui lòng hỗ trợ.\r\n"
        "Ngoài ra cho tôi hỏi giá gói Hosting VPS.\r\n"
        "Tiện thể, vui lòng gửi lại hóa đơn VAT đã phát hành.",
    )
    inbox = MockInbox([msg])
    agent = OrchestrationAgent(settings, inbox, skills_dir=Path("data/skills"))
    try:
        agent.store.connect().execute(
            "UPDATE site_instances SET last_restart_at=? WHERE domain=?",
            (agent.clock.now().isoformat(), "cooldown.vn"),
        )
        tick = agent.tick()
        assert tick["results"] == tick["sent"] == 1
        case_id = inbox.case_for(msg.msg_id)
        result, = agent.store.get_outbox(case_id)
        assert result["notification_kind"] == "result"
        status = ("Website truy cập được" if http_status == 200
                  else "Website không truy cập được")
        assert status + " tại thời điểm kiểm tra." in result["body"]
        assert "chưa thực hiện thêm lần khởi động lại" in result["body"]
        assert "Hosting VPS (3,500,000 đồng/tháng)" in result["body"]
        assert "Yêu cầu về hóa đơn VAT" in result["body"]
        assert "đang tiến hành kiểm tra" not in result["body"]
        assert not any(row["action_type"] == "hosting.service.restart"
                       for row in agent.store.get_receipts(case_id))
        assert agent.tick()["sent"] == 0
    finally:
        agent.stop()


def test_agent_reject_no_mutation_and_reports_decision(tmp_path):
    """Từ chối restore (lệnh nhân viên) -> task rejected, 0 mutation;
    email kết quả không bịa 'khôi phục thành công'."""
    settings = _env(tmp_path)
    inbox = MockInbox([EmailMessage(
        "m1", "minhanh@example.vn",
        "Vui lòng khôi phục dữ liệu cho shop-minh.vn từ bản sao lưu.",
        subject="[K] restore")])
    agent = OrchestrationAgent(settings, inbox, skills_dir=Path("data/skills"))
    agent.tick()
    conn = agent.store.connect()
    appr = conn.execute(
        "SELECT approval_id, case_id FROM approvals").fetchone()
    agent.store.decide_approval(appr["approval_id"], "rejected", "nv-web")
    from src.models.v2 import DomainEvent
    from src.storage.sqlite_store import new_id
    ev = DomainEvent(
        event_id=new_id("evt"), source="employee", external_event_id="X",
        type="approval.decided", case_id=appr["case_id"], actor="nv-web",
        occurred_at=agent.clock.now(),
        payload={"approval_id": appr["approval_id"], "decision": "rejected"})
    agent.store.insert_event(ev)
    agent.tick()   # worker áp dụng event + (nếu case kết) notify
    row = conn.execute(
        "SELECT state FROM tasks WHERE case_id=? AND handler='hosting.backup.restore'",
        (appr["case_id"],)).fetchone()
    assert row["state"] == "rejected"
    assert conn.execute(
        "SELECT restored_at FROM site_instances WHERE domain='shop-minh.vn'"
    ).fetchone()["restored_at"] is None
    result = next(r for r in agent.store.get_outbox(appr["case_id"])
                  if r["notification_kind"] == "result")
    assert "đã bị từ chối" in result["body"]
    agent.stop()

# ------------------------------------------------ 16/11: chong 'chay lai vo hạn'

class StubbornInbox(MockInbox):
    """Mô phỏng Gmail khi label 'đã xử lý' CHƯA kịp loại (eventual
    consistency): list_unread() CỨ TRẢ LẠI cùng email mỗi poll.

    Đây đúng hành vi gây 'ingested: 10' lặp vô hạn ở log thật (16/11):
    agent phải BI nhờ dedup BEN VUNG (outbox.inbound_msg_id), không
    phải nhờ label."""

    def mark_processed(self, msg_id, case_id):
        super().mark_processed(msg_id, case_id)  # map case_for vẫn chạy
        # nhưng list_unread LẶM SỞ (giữ toàn bộ message, như Gmail label chậm)

    def list_unread(self):
        return list(self.all_messages())


def test_agent_does_not_reingest_same_email_each_tick(tmp_path):
    """Bug (log that 16/11): Gmail tra lai 10 email cu moi poll -> agent
    phai BI (dedup qua outbox.inbound_msg_id), ingested=0 tu tick 2."""
    settings = _env(tmp_path, register=["minh@example.vn:shop-minh.vn:down"])
    inbox = StubbornInbox([EmailMessage(
        "m1", "minh@example.vn",
        "Website shop-minh.vn đang không chạy, vui lòng khởi động lại.",
        subject="[K] sự cố")])
    agent = OrchestrationAgent(settings, inbox, skills_dir=Path("data/skills"))
    assert agent.tick()["ingested"] == 1
    # tick 2 (chua den han SLA): inbox VAON tra lai email -> phai BI
    out2 = agent.tick()
    assert out2["ingested"] == 0 and out2["skipped"] >= 1
    agent.clock.advance(6 * 60)
    out3 = agent.tick()
    assert out3["ingested"] == 0 and out3["skipped"] >= 1, "tick 3 van phai BI"
    agent.stop()


def test_unknown_sender_marked_once_not_spun(tmp_path):
    """Email nguoi gui LẠ (khong co trong customers): duoc mark_processed
    LUON -> tick sau BI (khong ingest lai vo han, khong tao case bia)."""
    settings = _env(tmp_path, register=[])
    inbox = StubbornInbox([EmailMessage("x1", "lela@example.com",
                                         "Website abc.vn hoi, kiem tra giup.")])
    agent = OrchestrationAgent(settings, inbox, skills_dir=Path("data/skills"))
    assert agent.tick()["ingested"] == 1
    out2 = agent.tick()
    assert out2["ingested"] == 0, "unknown_sender phai duoc BI tu tick 2"
    agent.stop()


def test_dispatcher_backend_is_inbox_not_bound_method(tmp_path):
    """Sai (log that 16/11): backend='self.inbox.send_email' (function)
    -> moi send ra loi "'function' object has no attribute 'send_email'".
    Ddung: backend phai la ADAPTER (co phuong thuc send_email)."""
    class _FakeBackend:
        def __init__(self):
            self.sent = []
        def send_email(self, to, subject, body):
            self.sent.append((to, subject))
            return "gm-1"
    settings = _env(tmp_path, register=["minh@example.vn:shop-minh.vn:down"])
    inbox = MockInbox([EmailMessage(
        "m1", "minh@example.vn",
        "Website shop-minh.vn đang không chạy, vui lòng khởi động lại.")])
    backend = _FakeBackend()
    agent = OrchestrationAgent(settings, inbox, skills_dir=Path("data/skills"))
    agent.dispatcher.backend = backend
    agent.dispatcher.mode = "gmail"
    agent.dispatcher._allow = {m.sender.lower() for m in inbox.all_messages()}
    agent.tick()
    agent.clock.advance(6 * 60)
    agent.tick()
    assert backend.sent, " phai co email that duoc gui (sent>0)"
    agent.stop()
