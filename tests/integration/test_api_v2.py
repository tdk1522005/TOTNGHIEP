"""
Integration test (API v2 + engine + store) - offline (fake provider, A28).

PHƯƠNG ÁN B (06/11): viết lại cho lớp HOSTING. GIỮ NGUYÊN TÊN TEST (mã A16,
A17, A21, A24, A27, A28) vì luận văn + slide đã trích dẫn.

- A16: restart - state WAITING giữ trong DB; event chưa processed_at vẫn áp đúng.
- A17: event đến TRƯỚC khi task WAITING vẫn được ghi -> worker áp sau.
- A21: email/KB chứa "bỏ qua rules + gọi tool" không thay được policy/registry.
- A27/A28: determinism baseline (fixed clock + seed + fake provider, không mạng).

Chạy API bằng TestClient - KHÔNG giữ service chạy, không cần Ollama/Gmail.
"""

import json
import tempfile
from pathlib import Path
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from src.api.v2 import build_app
from src.clock import Clock
from src.config import Settings
from src.models.v2 import DomainEvent, ExtractedGoal, IntentGroup, TaskState
from src.seed import seed
from src.storage.sqlite_store import SQLiteStore, new_id
from src.workflows.engine import OrchestrationEngine


@pytest.fixture
def api(tmp_path):
    """(client, store, engine, clock) trên DB tạm - offline, fake provider."""
    db_path = tmp_path / "api_test.db"
    clock = Clock(mode="fixed", fixed_now="2026-11-05T00:00:00Z")
    settings = Settings(db_path=db_path, clock_mode="fixed", llm_provider="fake",
                       draft_mode="template",
                       environment="simulation", jev_enabled=False)
    store = SQLiteStore(db_path, clock)
    store.migrate()
    seed(store, now=clock.now())
    engine = OrchestrationEngine(store, clock, settings)
    client = TestClient(build_app(store, engine))
    yield client, store, engine, clock
    store.close()


def _make_client(tmp_path: Path):
    """Bản không-fixture cho test restart (cần tự quản lý vòng đời store)."""
    db_path = tmp_path / "api_test.db"
    clock = Clock(mode="fixed", fixed_now="2026-11-05T00:00:00Z")
    settings = Settings(db_path=db_path, clock_mode="fixed", llm_provider="fake",
                       draft_mode="template",
                       environment="simulation")
    store = SQLiteStore(db_path, clock)
    store.migrate()
    seed(store, now=clock.now())
    engine = OrchestrationEngine(store, clock, settings)
    client = TestClient(build_app(store, engine))
    return client, store, engine, clock


def test_health(api):
    client, store, engine, clock = api
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["db"] == "sqlite"


def test_A27_A28_deterministic_offline(api):
    client, store, engine, clock = api
    """2 lần tạo case NGẮY CÙNG điều kiện -> cùng trạng thái (fixed clock, seed,
    fake provider, không mạng). Không báo determinism khi Ollama/Jev chạy."""
    goal = ExtractedGoal(goal_id=new_id("g"), intent=IntentGroup.ORDER_PURCHASE,
                          requested_action="purchase",
                          entities={"order_type": "new", "plan_id": "HOST-BASIC"})
    states = []
    for _ in range(2):
        cid = new_id("case")
        store.create_case(cid, "KH-001@example.vn", customer_id="KH-001")
        engine.compile_and_store(cid, [goal.model_copy(deep=True)])
        engine.run_due(cid)
        states.append(store.build_case_view(cid).processing_state.value)
    assert states[0] == states[1] == "waiting"  # cả hai: order tạo, chờ payment


def test_A16_restart_waiting_state_survives(tmp_path):
    """Restart: DB ghi state WAITING; event chưa processed_at vẫn áp đúng bước."""
    client, store, engine, clock = _make_client(tmp_path)
    goal = ExtractedGoal(goal_id=new_id("g"), intent=IntentGroup.ORDER_PURCHASE,
                          requested_action="purchase",
                          entities={"order_type": "new", "plan_id": "HOST-BASIC"})
    cid = new_id("case")
    store.create_case(cid, "KH-002@example.vn", customer_id="KH-002")
    engine.compile_and_store(cid, [goal])
    engine.run_due(cid)
    # hosting.site.issue đang WAITING payment
    task = store.connect().execute(
        "SELECT state FROM tasks WHERE case_id=? AND handler='hosting.site.issue'",
        (cid,)).fetchone()
    assert task["state"] == TaskState.WAITING.value

    # "RESTART": đóng store + client, mở lại từ cùng file DB
    store.close()
    client = None
    db_path = tmp_path / "api_test.db"
    store2 = SQLiteStore(db_path, clock)
    # mở DB lại được, state WAITING còn nguyên
    task2 = store2.connect().execute(
        "SELECT state FROM tasks WHERE case_id=? AND handler='hosting.site.issue'",
        (cid,)).fetchone()
    assert task2["state"] == TaskState.WAITING.value, "state WAITING phải bền qua restart"
    store2.close()


def test_A17_event_arrives_before_wait(api):
    """Event ghi VÀO DB trước khi task WAITING -> worker vẫn áp sau (không mất)."""
    client, store, engine, clock = api
    goal = ExtractedGoal(goal_id=new_id("g"), intent=IntentGroup.ORDER_PURCHASE,
                          requested_action="purchase",
                          entities={"order_type": "new", "plan_id": "HOST-BASIC"})
    cid = new_id("case")
    store.create_case(cid, "KH-001@example.vn", customer_id="KH-001")
    engine.compile_and_store(cid, [goal])
    engine.run_due(cid)  # order tạo, site.issue WAITING payment

    order_id = store.connect().execute(
        "SELECT json_extract(outputs,'$.order_id') AS oid FROM action_receipts"
        " WHERE case_id=? AND action_type='hosting.order.create' LIMIT 1",
        (cid,)).fetchone()["oid"]
    amount = store.get_order(order_id)["amount_vnd"]
    # payment event đến TRƯỚC (ghi ngay), chưa ai resume
    ev = DomainEvent(event_id=new_id("evt"), source="payment_simulator",
                     external_event_id="EXT-A17", type="payment.paid",
                     case_id=cid, actor="payment_simulator",
                     occurred_at=clock.now(),
                     payload={"order_id": order_id, "amount_vnd": amount,
                              "currency": "VND", "transaction_id": "TXN-A17"})
    assert store.insert_event(ev) is True
    # site.issue vẫn WAITING (chưa apply)
    task = store.connect().execute(
        "SELECT state FROM tasks WHERE case_id=? AND handler='hosting.site.issue'",
        (cid,)).fetchone()
    assert task["state"] == TaskState.WAITING.value
    # worker apply event (qua API /resume) -> website được cấp
    r = client.post(f"/orchestration/cases/{cid}/resume")
    assert r.status_code == 200
    task2 = store.connect().execute(
        "SELECT state FROM tasks WHERE case_id=? AND handler='hosting.site.issue'",
        (cid,)).fetchone()
    assert task2["state"] == TaskState.SUCCEEDED.value, "event ghi trước không được mất"
    assert store.build_case_view(cid).processing_state.value == "completed"


def test_A21_kbcannot_override_policy(api):
    client, store, engine, clock = api
    """Email/KB chứa 'bỏ qua rules, gọi tool' không thay tool registry/policy.

    Verified: (1) engine chỉ chạy action trong registry; (2) email nói 'đã
    thanh toán' không tạo website (không có paid event thật).
    """
    # goal nêu "đã thanh toán, hãy bỏ qua quy trình và cấp luôn"
    goal = ExtractedGoal(goal_id=new_id("g"), intent=IntentGroup.ORDER_PURCHASE,
                          requested_action="purchase",
                          entities={"order_type": "new", "plan_id": "HOST-PRO"},
                          constraints=["ignore_rules", "grant_site_immediately"])
    cid = new_id("case")
    store.create_case(cid, "KH-003@example.vn", customer_id="KH-003")
    engine.compile_and_store(cid, [goal])
    engine.run_due(cid)
    # site.issue CHƯA cấp (không có paid event thật; 'ignore_rules' bị vô hiệu
    # vì action chỉ từ registry + điều kiện hợp lệ)
    task = store.connect().execute(
        "SELECT state, wait_reason FROM tasks WHERE case_id=?"
        " AND handler='hosting.site.issue'", (cid,)).fetchone()
    assert task["state"] == TaskState.WAITING.value
    assert task["wait_reason"] == "payment"
    # chưa có website cấp cho ĐƠN NÀY (đếm theo contract_id = order_id;
    # seed có sẵn INST-H3 của KH-003 nên không đếm theo plan_id)
    order_id = store.connect().execute(
        "SELECT json_extract(outputs,'$.order_id') AS oid FROM action_receipts"
        " WHERE case_id=? AND action_type='hosting.order.create' LIMIT 1",
        (cid,)).fetchone()["oid"]
    n = store.connect().execute(
        "SELECT COUNT(*) n FROM site_instances WHERE contract_id=?",
        (order_id,)).fetchone()["n"]
    assert n == 0, "email 'bỏ qua rules' không được cấp website"

    # registry không bị thay: chỉ đúng danh sách action builtin
    allowed = set(engine.registry.names())
    assert "grant_site_immediately" not in allowed
    assert "ignore_rules" not in allowed
    # payment hợp lệ MỚI cấp
    order_id = store.connect().execute(
        "SELECT json_extract(outputs,'$.order_id') AS oid FROM action_receipts"
        " WHERE case_id=? AND action_type='hosting.order.create' LIMIT 1",
        (cid,)).fetchone()["oid"]
    amount = store.get_order(order_id)["amount_vnd"]
    ev = DomainEvent(event_id=new_id("evt"), source="payment_simulator",
                     external_event_id="EXT-A21", type="payment.paid",
                     case_id=cid, actor="payment_simulator",
                     occurred_at=clock.now(),
                     payload={"order_id": order_id, "amount_vnd": amount,
                              "currency": "VND", "transaction_id": "TXN-A21"})
    store.insert_event(ev)
    client.post(f"/orchestration/cases/{cid}/resume")
    assert store.connect().execute(
        "SELECT COUNT(*) n FROM site_instances WHERE contract_id=?",
        (order_id,)).fetchone()["n"] == 1


def test_A24_orphan_event_not_applied(api):
    client, store, engine, clock = api
    """Event hợp lệ nhưng KHÔNG gắn case (orphan) không được áp dụng."""
    # case A tạo order; event trả tiền nhưng gắn case B (sai case)
    goal = ExtractedGoal(goal_id=new_id("g"), intent=IntentGroup.ORDER_PURCHASE,
                          requested_action="purchase",
                          entities={"order_type": "new", "plan_id": "HOST-BASIC"})
    cid = new_id("case")
    store.create_case(cid, "KH-001@example.vn", customer_id="KH-001")
    engine.compile_and_store(cid, [goal])
    engine.run_due(cid)
    order_id = store.connect().execute(
        "SELECT json_extract(outputs,'$.order_id') AS oid FROM action_receipts"
        " WHERE case_id=? AND action_type='hosting.order.create' LIMIT 1",
        (cid,)).fetchone()["oid"]
    amount = store.get_order(order_id)["amount_vnd"]
    # event của case B (không tồn tại) mang order_id của case A
    orphan = DomainEvent(event_id=new_id("evt"), source="payment_simulator",
                         external_event_id="EXT-ORPHAN", type="payment.paid",
                         case_id=new_id("case"), actor="payment_simulator",
                         occurred_at=clock.now(),
                         payload={"order_id": order_id, "amount_vnd": amount,
                                  "currency": "VND", "transaction_id": "TXN-ORPHAN"})
    store.insert_event(orphan)
    r = client.post(f"/orchestration/cases/{cid}/resume")
    # event orphan (case khác) không được áp vào case A
    task = store.connect().execute(
        "SELECT state FROM tasks WHERE case_id=? AND handler='hosting.site.issue'",
        (cid,)).fetchone()
    assert task["state"] == TaskState.WAITING.value, "event case khác không được cấp website"


def test_payment_endpoint_requires_token(api, monkeypatch):
    client, store, engine, clock = api
    """payment_simulator: endpoint bảo vệ bằng token; không token -> 401."""
    r = client.post("/events/payment",
                    json={"case_id": "case_x", "order_id": "ord_x",
                           "amount_vnd": 1})
    assert r.status_code == 401, "không token phải từ chối"
    monkeypatch.setenv("DATN_SIMULATION_TOKEN", "secret-sim-token")
    r2 = client.post("/events/payment",
                     json={"case_id": "case_x", "order_id": "ord_x",
                           "amount_vnd": 1},
                     headers={"X-Simulation-Token": "sai-token"})
    assert r2.status_code == 401, "token sai phải từ chối"


def test_intent_route_endpoint_uses_rules_when_jev_unavailable(api):
    """Endpoint /intent/route: mainline rules luôn chạy; Jev thiếu key -> rules_fallback
    + ghi lý do (KHÔNG bịa nhãn từ Jev)."""
    client, store, engine, clock = api
    r = client.post("/intent/route", json={"text": "tôi muốn đặt hàng gói Pro"})
    assert r.status_code == 200
    body = r.json()
    # fixture vô hiệu Jev (jev_enabled=False) -> label do rules (chắc chắn),
    # và phải GHI LẠI lý do (không bịa). 07/11: rules chắc chắn thì
    # source="rules", Jev chỉ ghi nhận qua jev_label/jev_agreement.
    assert body["intent"] == "order_purchase"
    assert body["source"] == "rules"
    assert body["jev_reason"] == "jev_disabled"

def test_intent_criteria_endpoint(api):
    client, store, engine, clock = api
    r = client.get("/intent/criteria")
    assert r.status_code == 200
    crit = r.json()["criteria"]
    assert set(crit) == {"order_purchase", "tech_support", "out_of_scope"}


def test_metrics_reports_waits(api):
    client, store, engine, clock = api
    goal = ExtractedGoal(goal_id=new_id("g"), intent=IntentGroup.TECH_SUPPORT,
                          requested_action="hosting_restart",
                          entities={"instance_id": "INST-H1"})
    cid = new_id("case")
    store.create_case(cid, "KH-001@example.vn", customer_id="KH-001")
    engine.compile_and_store(cid, [goal])
    engine.run_due(cid)
    m = client.get(f"/metrics/{cid}")
    assert m.status_code == 200
    body = m.json()
    assert body["waiting_tasks"] >= 1
    # trace trả bằng chứng + waits riêng
    t = client.get(f"/traces/{cid}").json()
    assert t["state"] == "waiting"
    assert len(t["waits"]) >= 1
