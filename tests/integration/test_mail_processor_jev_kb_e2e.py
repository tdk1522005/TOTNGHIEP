"""Offline E2E coverage for KB retrieval + Jev advisory/grounding."""
import json
from pathlib import Path

import pytest

from src.business.vps_backend import LocalWebHostingBackend
from src.services.decisions import Decision
from src.services.inbox import EmailMessage, MockInbox
from src.services.jev_multi import MultiIntentResult
from src.services.mail_pipeline import MailProcessor
from src.seed_hosting import seed_hosting


class FakeJev:
    def __init__(self, *, score=True, intent=True, ground=True):
        self.score = score
        self.intent = intent
        self.ground = ground

    def classify_intent(self, text, *, request_id=""):
        return Decision(available=self.intent, label="tech_support" if self.intent else None,
                        confidence=0.95 if self.intent else None, model="fake-jev")

    def rerank(self, query, passages, *, request_id=""):
        return Decision(available=self.score,
                        scores={str(i): float(9 - i) for i in range(len(passages))}
                        if self.score else {}, model="fake-jev")

    def ground_claim(self, claim, evidence, *, request_id=""):
        return Decision(available=self.ground, value=0.95 if self.ground else None,
                        model="fake-jev", reason="" if self.ground else "no_api_key")


def _processor(db, fake=None, mode="jev", *, multi=None):
    seed_hosting(db.store, now=db.clock.now())
    db.settings.orchestration_v2 = True
    db.settings.reranker_mode = mode
    inbox = MockInbox()
    return MailProcessor(db.store, db.engine, inbox, jev=fake,
                         jev_enabled=fake is not None, settings=db.settings, jev_multi=multi,
                         skills_dir=Path("data/skills")), inbox


def test_e2e_jev_kb_trace_and_multi_intent_retention(db):
    mp, inbox = _processor(db, FakeJev())
    msg = EmailMessage(msg_id="jev-kb-1", sender="minhanh@example.vn",
                       subject="shop-minh.vn", body=(
                           "shop-minh.vn đang không chạy, vui lòng khởi động lại. "
                           "Ngoài ra vui lòng sao lưu dữ liệu."))
    inbox.enqueue(msg)
    rec = mp.process_one(msg)
    assert rec.status == "processed"
    assert rec.goals >= 1
    assert rec.retrieval_trace["intent_advisory"]["label"] == "tech_support"
    assert rec.retrieval_trace["retrieval"]
    assert "grounding_checks" in rec.retrieval_trace
    row = db.store.connect().execute(
        "SELECT trace_json FROM processing_traces WHERE case_id=?", (rec.case_id,)
    ).fetchone()
    assert row is not None
    trace = json.loads(row["trace_json"])
    assert "jev" in trace["retrieval"][0]["rerank"]["actual_arm"]
    assert trace["retrieval"][0]["embedding"] == {"provider": "hash", "model": "hash_embedding"}
    assert "api_key" not in json.dumps(trace).lower()


def test_e2e_jev_unavailable_uses_weighted_with_reason(db):
    mp, inbox = _processor(db, FakeJev(score=False), mode="jev")
    msg = EmailMessage(msg_id="jev-kb-2", sender="minhanh@example.vn",
                       subject="shop-minh.vn", body="shop-minh.vn cần hỗ trợ.")
    inbox.enqueue(msg)
    rec = mp.process_one(msg)
    assert rec.status == "processed"
    rerank = rec.retrieval_trace["retrieval"][0]["rerank"]
    assert rerank["actual_arm"] == "weighted"
    assert rerank["fallback_reason"] == "jev_unavailable"


def test_e2e_no_jev_still_runs_deterministic_flow(db):
    mp, inbox = _processor(db, None, mode="jev")
    msg = EmailMessage(msg_id="jev-kb-3", sender="minhanh@example.vn",
                       subject="shop-minh.vn", body="shop-minh.vn cần hỗ trợ.")
    inbox.enqueue(msg)
    rec = mp.process_one(msg)
    assert rec.status == "processed"
    assert rec.retrieval_trace["intent_advisory"]["used"] is False
    assert rec.retrieval_trace["retrieval"]
    assert rec.grounded is True


class FakeJevMulti:
    def __init__(self, *intents, reason=""):
        self.intents = list(intents)
        self.reason = reason
        self.text = ""

    def branch_ab(self, text, *, request_id):
        self.text = text
        return MultiIntentResult(branch="AB", available=not self.reason,
                                 intents=self.intents, reason=self.reason, requests=2)


@pytest.mark.parametrize("body", [
    "Website shop-minh.vn đang lỗi cần hỗ trợ và gói Hosting Pro giá bao nhiêu?",
    "Chào anh chị, website shop-minh.vn đang lỗi cần hỗ trợ và gói Hosting Pro\r\n"
    "giá bao nhiêu?\r\n",
    "Website shop-minh.vn đang lỗi cần hỗ trợ và gói Hosting\nPro giá\nbao nhiêu?",
])
def test_jev_multi_recovers_separate_read_only_quote(db, body):
    multi = FakeJevMulti("tech_support", "order_purchase")
    mp, inbox = _processor(db, FakeJev(), multi=multi)
    msg = EmailMessage("multi-quote", "minhanh@example.vn", body)
    inbox.enqueue(msg)
    rec = mp.process_one(msg)

    assert rec.goals == 2
    goals = {row["requested_action"]: row for row in db.store.get_goals(rec.case_id)}
    support, quote = goals["support"], goals["inquiry"]
    assert support["requested_action"] == "support"
    assert "plan_id" not in json.loads(support["entities"])
    assert quote["requested_action"] == "inquiry"
    assert json.loads(quote["entities"])["plan_id"] == "HOST-PRO"
    view = db.store.build_case_view(rec.case_id)
    assert [task.handler for task in view.tasks if task.goal_id == quote["goal_id"]] == ["hosting.plan.lookup"]
    assert any(task.handler == "hosting.site.check" for task in view.tasks if task.goal_id == support["goal_id"])
    quote_receipt = next(r.outputs for r in view.business_results
                         if r.action_type == "hosting.plan.lookup" and r.outputs["goal_id"] == quote["goal_id"])
    price = quote_receipt["plan"]["price_vnd"]
    mail, = db.store.get_outbox(rec.case_id)
    assert mail["notification_kind"] == "result"
    assert f"Hosting Pro ({price:,} đồng/tháng)" in mail["body"]
    assert db.store.connect().execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0
    trace = mp.get_case_trace(rec.case_id)["intent_multi"]
    assert trace["rules_intents"] == ["tech_support"]
    assert trace["extra_intents"] == ["order_purchase"]
    assert trace["added_goals"][0]["goal_id"] == quote["goal_id"]
    assert trace["needs_confirmation"] == []



@pytest.mark.parametrize("prefer_check", [True, False])
def test_required_jev_ranking_controls_support_plan_and_multi_adds_quote(db, prefer_check):
    class RankedJev(FakeJev):
        def rerank(self, query, passages, *, request_id=""):
            scores = {}
            for i, passage in enumerate(passages):
                is_check = "Chẩn đoán trả về mã lỗi" in passage
                scores[str(i)] = 9.0 if is_check == prefer_check else 1.0
            return Decision(available=True, scores=scores, model="fake-jev")

    db.settings.require_jev_routing = True
    mp, inbox = _processor(db, RankedJev(),
                           multi=FakeJevMulti("tech_support", "order_purchase"))
    msg = EmailMessage("ranked-jev", "minhanh@example.vn",
                       "Website shop-minh.vn đang lỗi cần hỗ trợ và gói Hosting Pro giá bao nhiêu?")
    inbox.enqueue(msg)
    rec = mp.process_one(msg)

    assert rec.status == "processed"
    tasks = db.store.get_tasks(rec.case_id)
    assert any(task["handler"] == "hosting.plan.lookup" for task in tasks)
    assert any(task["handler"] == "hosting.site.check" for task in tasks)
    assert any(task["handler"] == "hosting.service.restart" for task in tasks) is not prefer_check
    goals = db.store.get_goals(rec.case_id)
    support = next(goal for goal in goals if goal["intent"] == "tech_support")
    routing = next(row for row in rec.retrieval_trace["retrieval"]
                   if row["goal_id"] == support["goal_id"])
    assert routing["rerank"]["actual_arm"] == "jev"
    assert routing["routing"]["operation"] == ("site_check" if prefer_check else "support")
    assert routing["hits"][0]["rrf_score"] > 0
    assert rec.retrieval_trace["intent_multi"]["added_goals"][0]["action"] == "inquiry"
    assert "Hosting Pro" in rec.email
    assert db.store.connect().execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0


@pytest.mark.parametrize("failed_component", ["jev_multi_intent", "jev_score"])
def test_required_jev_defers_before_registering_or_processing(db, failed_component):
    db.settings.require_jev_routing = True
    model = FakeJev(score=failed_component != "jev_score")
    review = FakeJevMulti("order_purchase",
                          reason="unavailable" if failed_component == "jev_multi_intent" else "")
    mp, inbox = _processor(db, model, multi=review)
    msg = EmailMessage("retry-jev", "new-customer@example.net", "Gói Hosting Pro giá bao nhiêu?")
    inbox.enqueue(msg)

    deferred = mp.process_one(msg)
    assert deferred.status == "model_deferred"
    assert deferred.retrieval_trace["failed_component"] == failed_component
    assert inbox.case_for(msg.msg_id) is None
    assert db.store.connect().execute("SELECT COUNT(*) FROM cases").fetchone()[0] == 0
    assert mp._resolve_customer(msg.sender) is None

    review.reason = ""
    model.score = True
    recovered = mp.process_one(msg)
    assert recovered.status == "processed"
    assert mp.process_one(msg).status == "dedup"



def test_required_jev_keeps_wrapped_restart_and_its_website_together(db):
    db.settings.require_jev_routing = True
    mp, inbox = _processor(db, FakeJev(), multi=FakeJevMulti("tech_support", "out_of_scope"))
    msg = EmailMessage(
        "wrapped-restart", "minhanh@example.vn",
        "Chào anh chị, website shop-chau.vn của tôi không truy cập được. Nhờ anh chị\r\n"
        "khởi động lại giúp tôi. Cảm ơn anh chị.",
    )
    inbox.enqueue(msg)
    rec = mp.process_one(msg)

    assert rec.status == "processed" and rec.goals == 1 and rec.state == "waiting"
    goal, = db.store.get_goals(rec.case_id)
    assert json.loads(goal["entities"])["unmatched_domains"] == ["shop-chau.vn"]
    assert "Tên miền shop-chau.vn không thuộc tài khoản" in rec.email
    assert "có nhiều website" not in rec.email
    assert sum(task["wait_reason"] == "customer_info"
               for task in db.store.get_tasks(rec.case_id)) == 1
    assert not db.store.get_receipts(rec.case_id)


@pytest.mark.parametrize("body", [
    "web shop-chau.vn khong khoi hoat dong, xuat cho toi hoa don ngay 2/12/2006",
    "Xuất cho tôi hóa đơn ngày 2/12/2006; website shop-chau.vn không hoạt động.",
])
def test_required_jev_preserves_website_issue_alongside_invoice(db, body):
    db.settings.require_jev_routing = True
    mp, inbox = _processor(db, FakeJev(), multi=FakeJevMulti(
        "order_purchase", "tech_support", "out_of_scope"))
    msg = EmailMessage("issue-and-invoice", "minhanh@example.vn", body)
    inbox.enqueue(msg)
    rec = mp.process_one(msg)

    assert rec.status == "processed" and rec.state == "waiting"
    assert {goal["intent"] for goal in db.store.get_goals(rec.case_id)} == {
        "tech_support", "out_of_scope",
    }
    assert "Tên miền shop-chau.vn không thuộc tài khoản" in rec.email
    assert "Yêu cầu về hóa đơn" in rec.email
    assert rec.retrieval_trace["intent_multi"]["needs_confirmation"] == []
    escalation, = db.store.open_escalations(rec.case_id)
    assert escalation["reason_code"] == "OUT_OF_SCOPE"
    assert not db.store.get_receipts(rec.case_id)


def test_required_retrieval_keeps_restore_approval_and_separate_check(db):
    db.settings.require_jev_routing = True
    mp, inbox = _processor(db, FakeJev(),
                           multi=FakeJevMulti("tech_support", "order_purchase"))
    msg = EmailMessage(
        "required-restore", "minhanh@example.vn",
        "Khôi phục dữ liệu web shop-minh.vn từ bản sao bkp-seed-h1 "
        "và kiểm tra trạng thái web shop-minh-vps.vn và cho tôi biết giá các gói hosting.",
    )
    inbox.enqueue(msg)
    rec = mp.process_one(msg)

    assert rec.status == "processed"
    added, = rec.retrieval_trace["intent_multi"]["added_goals"]
    assert added["action"] == "site_check" and added["source"] == "rules"
    assert {row["routing"]["operation"] for row in rec.retrieval_trace["retrieval"]} == {
        "restore", "site_check", "inquiry",
    }
    tasks = db.store.get_tasks(rec.case_id)
    restore = next(task for task in tasks if task["handler"] == "hosting.backup.restore")
    assert restore["state"] == "waiting" and restore["wait_reason"] == "approval"
    assert any(task["handler"] == "hosting.site.check"
               and task["goal_id"] != restore["goal_id"] and task["state"] == "succeeded"
               for task in tasks)
    assert any(task["handler"] == "hosting.plan.lookup" and task["state"] == "succeeded"
               for task in tasks)
    assert not any(r.action_type == "hosting.backup.restore"
                   for r in db.store.build_case_view(rec.case_id).business_results)


def test_rule_based_support_and_quote_keep_plan_on_quote_goal(db):
    multi = FakeJevMulti("tech_support", "order_purchase")
    mp, inbox = _processor(db, FakeJev(), multi=multi)
    msg = EmailMessage("rules-support-quote", "minhanh@example.vn",
                       "Website shop-minh.vn đang bị lỗi.\n"
                       "Ngoài ra cho tôi hỏi giá gói Hosting Business.")
    inbox.enqueue(msg)
    rec = mp.process_one(msg)

    support, quote = (next(g for g in db.store.get_goals(rec.case_id)
                           if g["requested_action"] == action) for action in ("support", "inquiry"))
    assert "plan_id" not in json.loads(support["entities"])
    assert json.loads(quote["entities"])["plan_id"] == "HOST-BUSINESS"
    assert "hosting.order.create" not in {task["handler"] for task in db.store.get_tasks(rec.case_id)}
    assert rec.retrieval_trace["intent_multi"]["added_goals"] == []
    assert rec.state == "completed" and rec.grounded
    assert "Hosting Business (" in rec.email
    assert db.store.connect().execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0


@pytest.mark.parametrize(("support_text", "wait_reason"), [
    ("Website shop-chau.vn không truy cập được, vui lòng khởi động lại.", "customer_info"),
    ("Vui lòng khôi phục shop-minh.vn từ bản sao bkp-seed-h1.", "approval"),
])
def test_quote_completes_while_website_goal_waits(db, support_text, wait_reason):
    mp, inbox = _processor(db, FakeJev(), multi=FakeJevMulti("tech_support", "order_purchase"))
    msg = EmailMessage("waiting-support-with-quote", "minhanh@example.vn",
                       support_text + "\nNgoài ra cho tôi hỏi giá gói Hosting Pro.")
    inbox.enqueue(msg)
    rec = mp.process_one(msg)

    assert rec.state == "waiting" and rec.goals == 2 and rec.grounded
    view = db.store.build_case_view(rec.case_id)
    assert any(w["wait_reason"] == wait_reason for w in view.waits)
    actions = {r.action_type for r in view.business_results}
    assert "hosting.plan.lookup" in actions
    assert not actions.intersection({"hosting.service.restart", "hosting.backup.restore", "hosting.order.create"})
    mail, = db.store.get_outbox(rec.case_id)
    assert mail["notification_kind"] == "reply"
    assert "Hosting Pro (450,000 đồng/tháng)" in mail["body"]


@pytest.mark.parametrize("body", [
    "Chào anh chị, vui lòng gửi giúp tôi hóa đơn VAT đã phát hành cho công ty tôi. Cảm ơn anh chị.",
    "Cho tôi hỏi có thể gửi lại hóa đơn VAT của gói Hosting Pro đã đăng ký tháng trước được không?",
])
def test_jev_purchase_suggestion_does_not_turn_an_invoice_into_a_sale(db, body):
    mp, inbox = _processor(db, FakeJev(), multi=FakeJevMulti("out_of_scope", "order_purchase"))
    msg = EmailMessage("vat-only", "minhanh@example.vn", body)
    inbox.enqueue(msg)
    rec = mp.process_one(msg)

    review = rec.retrieval_trace["intent_multi"]
    assert review["needs_confirmation"] == [] and review["added_goals"] == []
    assert review["ignored_intents"] == ["order_purchase"]
    assert rec.state == "rejected"
    assert db.store.get_case(rec.case_id)["processing_state"] == "rejected"
    goal, = db.store.get_goals(rec.case_id)
    assert (goal["intent"], goal["requested_action"], goal["state"]) == (
        "out_of_scope", "out_of_scope", "rejected")
    assert db.store.get_tasks(rec.case_id) == []
    escalation, = db.store.open_escalations(rec.case_id)
    assert escalation["reason_code"] == "OUT_OF_SCOPE"
    mail, = db.store.get_outbox(rec.case_id)
    assert "bộ phận phù hợp" in mail["body"]
    assert "Yêu cầu về hóa đơn VAT của Quý khách nằm ngoài phạm vi hỗ trợ tự động." in mail["body"]
    assert "tư vấn gói" not in mail["body"]


@pytest.mark.parametrize("body", [
    "Vui lòng gửi lại hóa đơn VAT và gói Hosting Pro giá bao nhiêu?",
    "Vui lòng gửi lại hóa đơn VAT.\r\n\r\nNgoài ra, gói Hosting Pro\r\ngiá bao nhiêu?",
])
def test_jev_keeps_a_separate_price_request_in_an_invoice_email(db, body):
    mp, inbox = _processor(db, FakeJev(), multi=FakeJevMulti("out_of_scope", "order_purchase"))
    msg = EmailMessage("vat-and-quote", "minhanh@example.vn", body)
    inbox.enqueue(msg)
    rec = mp.process_one(msg)

    assert rec.retrieval_trace["intent_multi"]["needs_confirmation"] == []
    assert {g["requested_action"] for g in db.store.get_goals(rec.case_id)} == {"out_of_scope", "inquiry"}
    assert [t["handler"] for t in db.store.get_tasks(rec.case_id)] == ["hosting.plan.lookup"]
    escalation, = db.store.open_escalations(rec.case_id)
    assert escalation["reason_code"] == "OUT_OF_SCOPE"
    mail, = db.store.get_outbox(rec.case_id)
    assert mail["notification_kind"] == "result"
    assert "bộ phận phù hợp" in mail["body"] and "Hosting Pro (" in mail["body"]
    assert "Yêu cầu về hóa đơn VAT của Quý khách nằm ngoài phạm vi hỗ trợ tự động." in mail["body"]
    assert db.store.connect().execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0


def test_jev_multi_asks_for_details_with_no_tasks_from_model_or_quoted_history(db):
    multi = FakeJevMulti("tech_support", "order_purchase")
    mp, inbox = _processor(db, FakeJev(), multi=multi)
    msg = EmailMessage("multi-ask", "minhanh@example.vn",
                       "Website shop-minh.vn bị lỗi, anh chị hỗ trợ giúp.\n"
                       "> Ngoài ra gói Hosting Pro giá bao nhiêu?")
    inbox.enqueue(msg)
    rec = mp.process_one(msg)

    assert rec.goals == 1
    assert "cho biết tên gói" in rec.email
    assert "Hosting Pro" not in multi.text
    assert rec.retrieval_trace["intent_multi"]["needs_confirmation"] == ["order_purchase"]
    view = db.store.build_case_view(rec.case_id)
    assert all(t.handler != "hosting.plan.lookup" for t in view.tasks)
    assert db.store.connect().execute("SELECT COUNT(*) FROM orders").fetchone()[0] == 0


def test_jev_multi_only_label_asks_without_creating_goal(db):
    mp, inbox = _processor(db, FakeJev(), multi=FakeJevMulti("tech_support"))
    msg = EmailMessage("multi-only", "minhanh@example.vn", "Chào anh chị, giúp tôi với.")
    inbox.enqueue(msg)
    rec = mp.process_one(msg)

    assert rec.status == "needs_clarification"
    assert rec.retrieval_trace["intent_multi"]["needs_confirmation"] == ["tech_support"]
    assert "vui lòng cho biết tên miền" in rec.email
    assert db.store.get_goals(rec.case_id) == []
    assert db.store.get_outbox(rec.case_id)[0]["notification_kind"] == "reply"


@pytest.mark.parametrize(("body", "source", "http"), [
    ("Chào anh chị, nhờ anh chị kiểm tra giúp tôi xem website shop-minh.vn hiện có hoạt động bình thường không. Cảm ơn anh chị.",
     "rules", 200),
    ("Kiem tra giup toi shop-minh.vn con truy cap duoc khong?", "rules", 503),
    ("Trang shop-minh.vn giờ ra sao rồi?", "jev_multi", 200),
])
def test_site_check_uses_verified_target_without_changing_hosting(db, monkeypatch, body, source, http):
    db.settings.vps_backend = "localweb"
    monkeypatch.setattr(LocalWebHostingBackend, "check_live",
                        lambda _backend, _instance: {"live": http == 200, "http_status": http})
    multi = FakeJevMulti("tech_support", "out_of_scope") if source == "jev_multi" else None
    mp, inbox = _processor(db, FakeJev(), multi=multi)
    conn = db.store.connect()
    conn.execute("UPDATE site_instances SET status='down' WHERE instance_id='INST-H1'")
    query = "SELECT status, last_restart_at, updated_at FROM site_instances WHERE instance_id='INST-H1'"
    before = dict(conn.execute(query).fetchone())
    msg = EmailMessage("site-check", "minhanh@example.vn", body)
    inbox.enqueue(msg)
    rec = mp.process_one(msg)

    assert rec.status == "processed" and rec.state == "completed" and rec.grounded
    added, = rec.retrieval_trace["intent_multi"]["added_goals"]
    assert added["source"] == source
    assert rec.retrieval_trace["intent_multi"]["needs_confirmation"] == []
    assert rec.retrieval_trace["retrieval"][0]["rerank"]["actual_arm"] == "jev"
    view = db.store.build_case_view(rec.case_id)
    assert [t.handler for t in view.tasks] == ["hosting.site.check"]
    receipt, = view.business_results
    assert receipt.outputs["instance_id"] == "INST-H1"
    assert receipt.outputs["live_check"]["http_status"] == http
    assert dict(conn.execute(query).fetchone()) == before
    mail, = db.store.get_outbox(rec.case_id)
    assert mail["notification_kind"] == "result"
    assert "website shop-minh.vn" in mail["body"]
    assert ("Website truy cập được" if http == 200 else "Website không truy cập được") in mail["body"]


@pytest.mark.parametrize("body", [
    "Kiểm tra giúp tôi tình trạng website.",
    "Kiểm tra giúp tôi shop-minh.vn và shop-chau.vn.",
    "Kiểm tra giúp tôi email contact@shop-minh.vn.",
    "Website của tôi ra sao?\n> Kiểm tra shop-minh.vn giúp tôi.",
    "Đừng kiểm tra shop-minh.vn.",
])
def test_site_check_does_not_guess_the_target_or_override_a_prohibition(db, body):
    mp, inbox = _processor(db, FakeJev(), multi=FakeJevMulti("tech_support"))
    msg = EmailMessage("site-check-unverified", "minhanh@example.vn", body)
    inbox.enqueue(msg)
    rec = mp.process_one(msg)

    assert rec.status == "needs_clarification"
    assert rec.retrieval_trace["intent_multi"]["added_goals"] == []
    assert db.store.get_tasks(rec.case_id) == []
    assert db.store.get_receipts(rec.case_id) == []


def test_jev_multi_failure_preserves_rule_based_processing(db):
    mp, inbox = _processor(db, FakeJev(), multi=FakeJevMulti(reason="API:TimeoutError"))
    msg = EmailMessage("multi-error", "minhanh@example.vn", "shop-minh.vn cần hỗ trợ.")
    inbox.enqueue(msg)
    rec = mp.process_one(msg)

    assert rec.status == "processed" and rec.goals == 1
    assert rec.retrieval_trace["intent_multi"]["reason"] == "API:TimeoutError"
    assert rec.retrieval_trace["intent_multi"]["added_goals"] == []


def test_unsupported_out_of_scope_suggestion_does_not_create_customer_question(db):
    multi = FakeJevMulti("tech_support", "out_of_scope")
    mp, inbox = _processor(db, FakeJev(), multi=multi)
    msg = EmailMessage("c1-false-extra", "minhanh@example.vn",
                       "Chào anh chị, nhờ hỗ trợ kiểm tra xem shop-minh.vn đang hoạt động bình thường không.")
    inbox.enqueue(msg)
    rec = mp.process_one(msg)

    review = rec.retrieval_trace["intent_multi"]
    assert review["extra_intents"] == review["ignored_intents"] == ["out_of_scope"]
    assert review["needs_confirmation"] == []
    assert "ngoài phần hosting" not in rec.email
    assert rec.goals == 1 and not db.store.open_escalations(rec.case_id)
    email, = db.store.get_outbox(rec.case_id)
    assert email["notification_kind"] == "result" and email["inbound_msg_id"] == msg.msg_id
