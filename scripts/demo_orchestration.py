"""
Demo CLI v2 (tài liệu bàn giao §17, §19): 9 demo cho giáo viên, offline, in
trace điều phối + thay đổi DB trước/sau.

    python -m scripts.demo_orchestration --scenario purchase_wait_resume --provider fake
    python -m scripts.demo_orchestration --scenario conditional_upgrade --provider fake
    python -m scripts.demo_orchestration --scenario duplicate_and_restart --provider fake
    python -m scripts.demo_orchestration --scenario missing_info_then_continue --provider fake
    python -m scripts.demo_orchestration --scenario multi_task_partial --provider fake
    python -m scripts.demo_orchestration --scenario tool_failure_recovery --provider fake
    python -m scripts.demo_orchestration --scenario hosting_order --provider fake
    python -m scripts.demo_orchestration --scenario hosting_restart_sla --provider fake
    python -m scripts.demo_orchestration --scenario hosting_restore_approval --provider fake
    python -m scripts.demo_orchestration --list

PHƯƠNG ÁN B (06/11): tất cả demo chạy trên LỚP HOSTING. Tên scenario giữ
nguyên (đã có trong tài liệu/slide) nhưng nội dung là website hosting.

Demo dùng DB RIÊNG cho mỗi run (file tạm) - không xóa DB đang chạy, không
gọi mạng (provider fake), không in secret.
"""

import argparse
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.clock import Clock, parse_iso
from src.config import Settings
from src.models.v2 import DomainEvent, ExtractedGoal, IntentGroup
from src.seed import seed
from src.seed_hosting import seed_hosting
from src.storage.sqlite_store import SQLiteStore, new_id
from src.workflows.engine import OrchestrationEngine

FIXED_NOW = "2026-11-05T00:00:00Z"


def _setup(orchestration_v2=False):
    tmp = tempfile.TemporaryDirectory(prefix="datn_demo_")
    db_path = Path(tmp.name) / "demo.db"
    clock = Clock(mode="fixed", fixed_now=FIXED_NOW)
    settings = Settings(db_path=db_path, clock_mode="fixed", llm_provider="fake",
                        environment="simulation", orchestration_v2=orchestration_v2)
    store = SQLiteStore(db_path, clock)
    store.migrate()
    seed(store, now=clock.now())
    seed_hosting(store, now=clock.now())   # lớp hosting (tuần 10)
    engine = OrchestrationEngine(store, clock, settings)
    return tmp, store, engine, clock


def _goal(goal_id, intent, action, entities, conditions=None, constraints=None):
    return ExtractedGoal(
        goal_id=goal_id, intent=IntentGroup(intent), requested_action=action,
        entities=entities, conditions=list(conditions or []),
        constraints=list(constraints or []),
    )


def _snapshot(store):
    """Ảnh chụp DB trước/sau (chỉ bảng nghiệp vụ quan trọng)."""
    conn = store.connect()
    def rows(q):
        return [dict(r) for r in conn.execute(q).fetchall()]
    return {
        "orders": rows("SELECT order_id, customer_id, product_id, order_type, amount_vnd,"
                       " status FROM orders ORDER BY order_id"),
        "contracts": rows("SELECT contract_id, customer_id, service_type, status,"
                          " end_date FROM contracts ORDER BY contract_id"),
        "receipts": rows("SELECT receipt_id, action_type, status, business_object_ids"
                         " FROM action_receipts ORDER BY created_at"),
        "site_instances": rows("SELECT instance_id, customer_id, plan_id, status,"
                               " quota_used_pct FROM site_instances ORDER BY instance_id"),
        "backups": rows("SELECT backup_id, instance_id, size_mb FROM backups"
                        " ORDER BY backup_id"),
    }


def _print_case(store, engine, case_id, title):
    print("\n" + "=" * 78)
    print(f"  {title}")
    print("=" * 78)
    view = store.build_case_view(case_id)
    print(f"case_id      : {case_id}")
    print(f"trạng thái   : {view.processing_state.value}")
    print(f"delivery     : {view.delivery_state.value}")
    print("\n-- GOAL OUTCOMES --")
    for g in view.goal_outcomes:
        # .value: Python 3.12 in str(Enum) thành "IntentGroup.X" thay vì "x"
        print(f"  [{g.status:9}] goal={g.goal_id} intent={g.intent.value} "
              f"cầnKH={g.requires_customer_action}")
    print("\n-- TASKS --")
    for t in view.tasks:
        wr = f" wait={t.wait_reason.value}" if t.wait_reason else ""
        print(f"  [{t.state.value:12}] {t.handler:22} goal={t.goal_id}{wr}"
              f"{('  ' + (t.wait_detail or '')) if t.wait_detail else ''}")
    print("\n-- ACTION RECEIPTS (bằng chứng đã thực thi) --")
    for r in view.business_results:
        print(f"  {r.status.value:10} {r.action_type:20} "
              f"objects={r.business_object_ids} receipt={r.receipt_id}")
    if view.waits:
        print("\n-- WAITS (lý do chờ riêng) --")
        for w in view.waits:
            print(f"  task={w['task_id']} reason={w['wait_reason']}  {w['detail']}")
    return view


def _diff(before, after):
    print("\n-- THAY ĐỔI DB --")
    for table in ("orders", "contracts", "receipts",
                  "site_instances", "backups"):
        b = {json.dumps(x, sort_keys=True) for x in before[table]}
        a = {json.dumps(x, sort_keys=True) for x in after[table]}
        for item in sorted(a - b):
            print(f"  + {table}: {item}")
        for item in sorted(b - a):
            print(f"  - {table}: {item}")


# ---------------------------------------------------------------- scenarios
def demo_purchase_wait_resume(store, engine, clock):
    """Demo 1: mua gói hosting -> chờ thanh toán -> thanh toán -> cấp website."""
    case_id = new_id("case")
    store.create_case(case_id, "KH-001@example.vn", customer_id="KH-001")
    goal = _goal(new_id("g"), "order_purchase", "purchase",
                 {"order_type": "new", "plan_id": "HOST-BASIC"})
    engine.compile_and_store(case_id, [goal])
    engine.run_due(case_id)
    _print_case(store, engine, case_id, "DEMO 1 — MUA GÓI HOSTING & CHỜ THANH TOÁN")

    order_id = store.connect().execute(
        "SELECT json_extract(outputs,'$.order_id') AS oid FROM action_receipts"
        " WHERE case_id=? AND action_type='hosting.order.create' LIMIT 1", (case_id,)).fetchone()["oid"]
    amount = store.get_order(order_id)["amount_vnd"]
    print(f"\n-> gửi payment event hợp lệ cho order {order_id} "
          f"(amount={amount})")
    ev = DomainEvent(event_id=new_id("evt"), source="payment_simulator",
                     external_event_id="EXT-DEMO-1", type="payment.paid",
                     case_id=case_id, actor="payment_simulator",
                     occurred_at=clock.now(),
                     payload={"order_id": order_id, "amount_vnd": amount,
                              "currency": "VND", "transaction_id": "TXN-DEMO-1"})
    store.insert_event(ev)
    engine.resume_from_event(ev)
    engine.run_due(case_id)
    _print_case(store, engine, case_id,
                "DEMO 1 (tiếp) — SAU THANH TOÁN: ĐÃ CẤP WEBSITE")


def demo_conditional_upgrade(store, engine, clock):
    """Demo 2: hỗ trợ QUOTA_EXCEEDED -> nhánh nâng gói có điều kiện, giữ website."""
    case_id = new_id("case")
    store.create_case(case_id, "KH-002@example.vn", customer_id="KH-002")
    goal = _goal(new_id("g"), "tech_support", "hosting_support",
                 {"instance_id": "INST-H2",
                  "order_type": "upgrade", "plan_id": "HOST-PRO",
                  "from_plan_id": "HOST-BASIC"},
                 conditions=["diagnosis_is=QUOTA_EXCEEDED"])
    engine.compile_and_store(case_id, [goal])
    engine.run_due(case_id)
    _print_case(store, engine, case_id,
                "DEMO 2 — HỖ TRỢ + NHÁNH NÂNG GÓI CÓ ĐIỀU KIỆN (giữ website)")

    order_id = store.connect().execute(
        "SELECT json_extract(outputs,'$.order_id') AS oid FROM action_receipts"
        " WHERE case_id=? AND action_type='hosting.order.create' LIMIT 1", (case_id,)).fetchone()["oid"]
    amount = store.get_order(order_id)["amount_vnd"]
    ev = DomainEvent(event_id=new_id("evt"), source="payment_simulator",
                     external_event_id="EXT-DEMO-2", type="payment.paid",
                     case_id=case_id, actor="payment_simulator",
                     occurred_at=clock.now(),
                     payload={"order_id": order_id, "amount_vnd": amount,
                              "currency": "VND", "transaction_id": "TXN-DEMO-2"})
    store.insert_event(ev)
    engine.resume_from_event(ev)
    engine.run_due(case_id)
    _print_case(store, engine, case_id,
                "DEMO 2 (tiếp) — SAU THANH TOÁN: ĐÃ NÂNG GÓI WEBSITE")


def demo_duplicate_and_restart(store, engine, clock):
    """Demo 3: event lặp + chạy lại worker -> không tạo nghiệp vụ trùng."""
    case_id = new_id("case")
    store.create_case(case_id, "KH-001@example.vn", customer_id="KH-001")
    goal = _goal(new_id("g"), "order_purchase", "purchase",
                 {"order_type": "new", "plan_id": "HOST-BASIC"})
    engine.compile_and_store(case_id, [goal])
    engine.run_due(case_id)
    order_id = store.connect().execute(
        "SELECT json_extract(outputs,'$.order_id') AS oid FROM action_receipts"
        " WHERE case_id=? AND action_type='hosting.order.create' LIMIT 1", (case_id,)).fetchone()["oid"]
    amount = store.get_order(order_id)["amount_vnd"]
    ev = DomainEvent(event_id=new_id("evt"), source="payment_simulator",
                     external_event_id="EXT-DEMO-3", type="payment.paid",
                     case_id=case_id, actor="payment_simulator",
                     occurred_at=clock.now(),
                     payload={"order_id": order_id, "amount_vnd": amount,
                              "currency": "VND", "transaction_id": "TXN-DEMO-3"})
    store.insert_event(ev)
    engine.resume_from_event(ev)
    engine.run_due(case_id)
    n_orders = store.connect().execute("SELECT COUNT(*) n FROM orders").fetchone()["n"]
    n_sites = store.connect().execute("SELECT COUNT(*) n FROM site_instances").fetchone()["n"]

    print("\n" + "=" * 78)
    print("  DEMO 3 — EVENT LẶP / RESTART: KHÔNG TẠO NGHIỆP VỤ TRÙNG")
    print("=" * 78)
    print(f"sau lần chạy đầu : orders={n_orders} site_instances={n_sites}")
    # chạy lại worker + áp lại event trùng
    ev2 = DomainEvent(event_id=new_id("evt"), source="payment_simulator",
                      external_event_id="EXT-DEMO-3", type="payment.paid",
                      case_id=case_id, actor="payment_simulator",
                      occurred_at=clock.now(),
                      payload={"order_id": order_id, "amount_vnd": amount,
                               "currency": "VND", "transaction_id": "TXN-DEMO-3"})
    inserted = store.insert_event(ev2)
    print(f"insert event trùng (cùng external_event_id) -> {inserted} "
          f"(False = đã bị chặn)")
    engine.run_due(case_id)
    n_orders2 = store.connect().execute("SELECT COUNT(*) n FROM orders").fetchone()["n"]
    n_sites2 = store.connect().execute("SELECT COUNT(*) n FROM site_instances").fetchone()["n"]
    print(f"sau khi chạy lại : orders={n_orders2} site_instances={n_sites2}")
    assert n_orders2 == n_orders and n_sites2 == n_sites, "tạo trùng!"
    print("=> KHÔNG tạo trùng order/website. OK")
    _print_case(store, engine, case_id, "DEMO 3 — TRẠNG THÁI SAU RESTART")


def demo_missing_info_then_continue(store, engine, clock):
    """Demo 4: thiếu thông tin -> hỏi khách -> khách bổ sung -> tiếp tục."""
    case_id = new_id("case")
    store.create_case(case_id, "KH-001@example.vn", customer_id="KH-001")
    # KH-001 có 2 website (INST-H1, INST-H7) -> phải hỏi khách website nào
    goal = _goal(new_id("g"), "tech_support", "hosting_support", {})
    engine.compile_and_store(case_id, [goal])
    engine.run_due(case_id)
    view = _print_case(store, engine, case_id,
                       "DEMO 4 — THIẾU THÔNG TIN (chờ khách)")

    print("\n-> khách bổ sung: instance_id = INST-H1")
    engine.resume_with_customer_info(case_id, goal.goal_id, {"instance_id": "INST-H1"})
    engine.run_due(case_id)
    _print_case(store, engine, case_id,
                "DEMO 4 (tiếp) — SAU BỔ SUNG: ĐÃ TIẾP TỤC CHẨN ĐOÁN")


def demo_multi_task_partial(store, engine, clock):
    """Demo 5: 2 tác vụ độc lập - inquiry xong, transfer chờ -> partial."""
    case_id = new_id("case")
    store.create_case(case_id, "KH-004@example.vn", customer_id="KH-004")
    g1 = _goal(new_id("g0"), "order_purchase", "inquiry", {"plan_id": "HOST-PRO"})
    g2 = _goal(new_id("g1"), "tech_support", "hosting_backup_restore",
               {"instance_id": "INST-H4"})
    engine.compile_and_store(case_id, [g1, g2])
    engine.run_due(case_id)
    _print_case(store, engine, case_id,
                "DEMO 5 — HAI TÁC VỤ: MỘT XONG, MỘT CHỜ (partial)")


def demo_tool_failure_recovery(store, engine, clock):
    """Demo 6: lỗi công cụ -> retry/failure; kết quả đã thành công được giữ."""
    case_id = new_id("case")
    store.create_case(case_id, "KH-006@example.vn", customer_id="KH-006")
    # INST-H6: hợp đồng HẾT HẠN -> restart bị chặn bởi policy
    # (terminal error, KHÔNG retry, không mutation)
    goal = _goal(new_id("g"), "tech_support", "hosting_restart",
                 {"instance_id": "INST-H6"})
    engine.compile_and_store(case_id, [goal])
    engine.run_due(case_id)
    _print_case(store, engine, case_id,
                "DEMO 6 — LỖI CÔNG CỤ (HĐ HẾT HẠN): KHÔNG MUTATION, KHÔNG RETRY")

    # Lỗi tạm thời: sửa thẳng handler để ném lỗi -> RETRY_SCHEDULED
    print("\n-> mô phỏng lỗi tạm thời (transient) ở action hosting.order.create")
    case2 = new_id("case")
    store.create_case(case2, "KH-005@example.vn", customer_id="KH-005")
    g = _goal(new_id("g"), "order_purchase", "purchase",
              {"order_type": "new", "plan_id": "HOST-BASIC"})
    engine.compile_and_store(case2, [g])
    original = engine.registry._actions["hosting.order.create"].handler

    def flaky(ctx, task):
        from src.workflows.actions import HandlerOutcome
        return HandlerOutcome("retry_failed", retryable=True,
                              error_code="TRANSIENT_DB_ERROR")
    engine.registry._actions["hosting.order.create"].handler = flaky
    engine.run_due(case2)
    rows = store.get_tasks(case2)
    for r in rows:
        print(f"  [{r['state']:14}] {r['handler']:22} attempts={r['attempts']} "
              f"next={r['next_attempt_at']}")
    print("=> lỗi tạm thời -> RETRY_SCHEDULED có lịch trong DB (không retry mù)")
    engine.registry._actions["hosting.order.create"].handler = original


def demo_hosting_order(store, engine, clock):
    """Demo 7 (hosting): mua gói hosting -> chờ thanh toán -> cấp website."""
    case_id = new_id("case")
    store.create_case(case_id, "KH-001@example.vn", customer_id="KH-001")
    goal = _goal(new_id("g"), "order_purchase", "purchase_hosting",
                 {"order_type": "new", "plan_id": "HOST-PRO"})
    engine.compile_and_store(case_id, [goal])
    engine.run_due(case_id)
    _print_case(store, engine, case_id,
                "DEMO 7 — HOSTING: MUA GÓI PRO & CHỜ THANH TOÁN")

    order_id = store.connect().execute(
        "SELECT json_extract(outputs,'$.order_id') AS oid FROM action_receipts"
        " WHERE case_id=? AND action_type='hosting.order.create' LIMIT 1",
        (case_id,)).fetchone()["oid"]
    ev = DomainEvent(event_id=new_id("evt"), source="payment_simulator",
                     external_event_id="EXT-DEMO-7", type="payment.paid",
                     case_id=case_id, actor="payment_simulator",
                     occurred_at=clock.now(),
                     payload={"order_id": order_id, "amount_vnd": 450_000,
                              "currency": "VND", "transaction_id": "TXN-DEMO-7"})
    store.insert_event(ev)
    engine.resume_from_event(ev)
    engine.run_due(case_id)
    _print_case(store, engine, case_id,
                "DEMO 7 (tiếp) — SAU THANH TOÁN: ĐÃ CẤP WEBSITE")


def demo_hosting_restart_sla(store, engine, clock):
    """Demo 8 (hosting): website lỗi -> restart -> CHỜ SLA 5 phút -> mới chốt."""
    case_id = new_id("case")
    store.create_case(case_id, "KH-001@example.vn", customer_id="KH-001")
    goal = _goal(new_id("g"), "tech_support", "hosting_restart",
                 {"instance_id": "INST-H1"})
    engine.compile_and_store(case_id, [goal])
    engine.run_due(case_id)
    _print_case(store, engine, case_id,
                "DEMO 8 — HOSTING: ĐÃ GỬI LỆNH RESTART, ĐANG CHỜ SLA 5 PHÚT")

    inst = store.connect().execute(
        "SELECT status FROM site_instances WHERE instance_id='INST-H1'").fetchone()
    print(f"\n-> trạng thái website sau lệnh: {inst['status']}")
    print("-> hệ thống CHƯA báo khách là đã xong (đúng: chưa qua SLA)")
    print("\n-> tua đồng hồ qua 6 phút (quá SLA 5p), chạy lại worker")
    clock.advance(6 * 60)
    engine.run_due(case_id)
    inst = store.connect().execute(
        "SELECT status FROM site_instances WHERE instance_id='INST-H1'").fetchone()
    print(f"-> trạng thái website sau khi qua SLA: {inst['status']}")
    _print_case(store, engine, case_id,
                "DEMO 8 (tiếp) — SAU SLA: ĐÃ CHỐT KẾT QUẢ")


def demo_hosting_restore_approval(store, engine, clock):
    """Demo 9 (hosting): khôi phục dữ liệu -> PHẢI có người duyệt."""
    case_id = new_id("case")
    store.create_case(case_id, "KH-001@example.vn", customer_id="KH-001")
    goal = _goal(new_id("g"), "tech_support", "hosting_backup_restore",
                 {"instance_id": "INST-H1"})
    engine.compile_and_store(case_id, [goal])
    engine.run_due(case_id)
    _print_case(store, engine, case_id,
                "DEMO 9 — HOSTING: KHÔI PHỤC DỮ LIỆU, CHỜ NHÂN VIÊN DUYỆT")

    appr = store.connect().execute(
        "SELECT approval_id FROM approvals WHERE case_id=?", (case_id,)).fetchone()
    inst = store.connect().execute(
        "SELECT restored_at FROM site_instances WHERE instance_id='INST-H1'").fetchone()
    print(f"\n-> approval đã tạo: {appr['approval_id']}")
    print(f"-> restored_at (phải còn None = chưa ghi đè): {inst['restored_at']}")
    print("-> dữ liệu đang chạy CHƯA bị ghi đè. Chờ nhân viên duyệt.")

    store.decide_approval(appr["approval_id"], "approved", "nv-binh")
    ev = DomainEvent(event_id=new_id("evt"), source="approver",
                     external_event_id="EXT-DEMO-9", type="approval.decided",
                     case_id=case_id, actor="nv-binh", occurred_at=clock.now(),
                     payload={"approval_id": appr["approval_id"],
                              "decision": "approved"})
    store.insert_event(ev)
    engine.resume_from_event(ev)
    engine.run_due(case_id)
    inst = store.connect().execute(
        "SELECT restored_at FROM site_instances WHERE instance_id='INST-H1'").fetchone()
    print(f"\n-> sau khi duyệt, restored_at = {inst['restored_at']}")
    _print_case(store, engine, case_id,
                "DEMO 9 (tiếp) — SAU KHI DUYỆT: ĐÃ KHÔI PHỤC")


SCENARIOS = {
    "purchase_wait_resume": demo_purchase_wait_resume,
    "conditional_upgrade": demo_conditional_upgrade,
    "duplicate_and_restart": demo_duplicate_and_restart,
    "missing_info_then_continue": demo_missing_info_then_continue,
    "multi_task_partial": demo_multi_task_partial,
    "tool_failure_recovery": demo_tool_failure_recovery,
    "hosting_order": demo_hosting_order,
    "hosting_restart_sla": demo_hosting_restart_sla,
    "hosting_restore_approval": demo_hosting_restore_approval,
}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Demo orchestration v2 (offline)")
    ap.add_argument("--scenario", choices=sorted(SCENARIOS))
    ap.add_argument("--provider", default="fake", choices=["fake", "ollama", "hosted"])
    ap.add_argument("--v2", action="store_true",
                    help="bật Orchestration V2 (task hậu kiểm + escalation)")
    ap.add_argument("--list", action="store_true")
    args = ap.parse_args(argv)
    if args.list or not args.scenario:
        print("scenarios:")
        for k in sorted(SCENARIOS):
            print("  -", k)
        return 0
    if args.provider != "fake":
        print(f"[demo] provider={args.provider}: demo M1 chạy offline với engine; "
              f"LLM chưa nối vào đường demo này (M2).")
    tmp, store, engine, clock = _setup(orchestration_v2=args.v2)
    if args.v2:
        print("[V2] orchestration v2 bật (hậu kiểm + escalation)")
    try:
        before = _snapshot(store)
        SCENARIOS[args.scenario](store, engine, clock)
        after = _snapshot(store)
        _diff(before, after)
        print("\n[DEMO] hoàn tất (offline, provider=fake, DB tạm tự hủy).")
    finally:
        store.close()
        tmp.cleanup()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
