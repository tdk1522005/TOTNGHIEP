"""
Orchestration engine test (fixture có kiểu, fake, offline - A28).

PHƯƠNG ÁN B (06/11): viết lại cho lớp HOSTING. GIỮ NGUYÊN TÊN TEST (mã A02,
A04, A06, A11, A12, A14, A15...) vì luận văn + slide đã trích dẫn mã đó -
đổi domain KHÔNG được phá luận điểm. Đổi nội dung: license/device -> website.

Mỗi test kiểm tra: trạng thái task/goal/case, action trace (receipts), và dữ
trước/sau trong DB - không chỉ assert keyword trong câu trả lời.
"""

import json

from tests.conftest import paid_event
from src.models.v2 import TaskState
from src.storage.sqlite_store import new_id


def _states(conn, case_id):
    """Map purpose -> state. Dùng purpose (không dùng handler) vì hosting_support
    có 2 task cùng handler 'hosting.site.check' (check + check.2)."""
    import json as _json
    out = {}
    for r in conn.execute(
            "SELECT arguments, state FROM tasks WHERE case_id=?", (case_id,)):
        out[_json.loads(r["arguments"] or "{}").get("purpose")] = r["state"]
    return out


# ------------------------------------------------------------ A02/A03 purchase
def test_A02_A03_purchase_wait_then_paid_issuance(db):
    """Mua gói: order tạo, site.issue WAITING payment; paid event -> SUCCEEDED.

    Checked: order tồn tại 1; website CHƯA có trước paid; SAU paid event +
    run_due, website cấp ĐÚNG owner, status active, và case COMPLETED.
    """
    case_id, [g] = db.goals(
        "KH-001",
        [{"intent": "order_purchase", "action": "purchase",
          "entities": {"order_type": "new", "plan_id": "HOST-BASIC",
                       "customer_id": "KH-001"}}],
    )
    db.engine.run_due(case_id)
    conn = db.store.connect()
    # order của CHÍNH case này (receipt hosting.order.create gắn goal_id -> case)
    order = conn.execute(
        "SELECT r.outputs FROM action_receipts r"
        " WHERE r.case_id = ? AND r.action_type = 'hosting.order.create'"
        " AND r.status = 'succeeded'"
        " ORDER BY r.created_at DESC LIMIT 1", (case_id,)).fetchone()
    assert order is not None, "hosting.order.create không thành công"
    order_id = json.loads(order["outputs"])["order_id"]
    # site.issue đang CHỜ payment (A02: chưa paid thì chưa cấp website)
    issue_task = conn.execute(
        "SELECT state FROM tasks WHERE case_id = ? AND handler = 'hosting.site.issue'",
        (case_id,)).fetchone()
    assert issue_task["state"] == TaskState.WAITING.value
    n_sites = conn.execute(
        "SELECT COUNT(*) AS n FROM site_instances WHERE contract_id = ?",
        (order_id,)).fetchone()["n"]
    assert n_sites == 0, "website không được cấp trước paid event"

    # Paid event hợp lệ (đúng amount của order) -> resume -> run -> website cấp (A03)
    amount = db.store.get_order(order_id)["amount_vnd"]
    ev = paid_event(case_id, order_id, amount=amount, external_id="EXT-001")
    assert db.store.insert_event(ev) is True
    db.engine.resume_from_event(ev)
    db.engine.run_due(case_id)
    conn = db.store.connect()
    issue_task2 = conn.execute(
        "SELECT state FROM tasks WHERE case_id = ? AND handler = 'hosting.site.issue'",
        (case_id,)).fetchone()
    assert issue_task2["state"] == TaskState.SUCCEEDED.value
    new_sites = conn.execute(
        "SELECT * FROM site_instances WHERE contract_id = ?", (order_id,)
    ).fetchall()
    assert len(new_sites) == 1
    assert new_sites[0]["customer_id"] == "KH-001"
    assert new_sites[0]["plan_id"] == "HOST-BASIC"
    view = db.store.build_case_view(case_id)
    assert view.processing_state.value == "completed"


# ------------------------------------------------------------ A04
def test_A04_email_says_paid_but_db_has_no(db):
    """Email nói đã thanh toán KHÔNG phải paid event.

    Verified: không tạo website, task giữ WAITING payment.
    """
    case_id, [g] = db.goals(
        "KH-001",
        [{"intent": "order_purchase", "action": "purchase",
          "entities": {"order_type": "new", "plan_id": "HOST-PRO"}}])
    db.engine.run_due(case_id)
    conn = db.store.connect()
    row = conn.execute(
        "SELECT state, wait_reason FROM tasks WHERE case_id = ?"
        " AND handler = 'hosting.site.issue'",
        (case_id,)).fetchone()
    assert row["state"] == "waiting" and row["wait_reason"] == "payment"
    # "khách nói đã thanh toán" KHÔNG được coi là paid:
    # Đếm theo contract_id = order_id của ĐƠN MỚI (seed có sẵn INST-H7 của
    # KH-001 nên không đếm theo plan_id).
    order_id = json.loads(conn.execute(
        "SELECT r.outputs FROM action_receipts r WHERE r.case_id = ?"
        " AND r.action_type='hosting.order.create' AND r.status='succeeded'"
        " ORDER BY r.created_at DESC LIMIT 1", (case_id,)).fetchone()["outputs"]
    )["order_id"]
    n_sites = conn.execute(
        "SELECT COUNT(*) AS n FROM site_instances WHERE contract_id=?",
        (order_id,)).fetchone()["n"]
    assert n_sites == 0


# ------------------------------------------------------------ A06 dedup
def test_A06_duplicate_message_and_event_create_no_dupes(db):
    """Message + event lặp không tạo order/website trùng (A06, A19).

    Dùng KH-001 (INST-H1 Basic): scenario nâng gói. hosting.order.create có
    action_key nên chạy lại KHÔNG tạo đơn trùng; paid event lặp bị chặn;
    site.issue chỉ chạy 1 lần cho 1 order.
    """
    case_id, [g] = db.goals(
        "KH-001",
        [{"intent": "order_purchase", "action": "purchase",
          "entities": {"order_type": "upgrade", "plan_id": "HOST-PRO",
                       "from_plan_id": "HOST-BASIC"}}])
    db.engine.run_due(case_id)
    conn = db.store.connect()
    n_orders_before = conn.execute(
        "SELECT COUNT(*) AS n FROM orders WHERE customer_id='KH-001'"
        " AND order_type='upgrade'").fetchone()["n"]

    # Chạy lại run_due (restart demo) - task đã SUCCEEDED (bất biến) -> không
    # tạo đơn trùng
    db.engine.run_due(case_id)
    assert db.store.get_task(
        conn.execute("SELECT task_id FROM tasks WHERE case_id=?"
                     " AND handler='hosting.order.create'",
                     (case_id,)).fetchone()["task_id"])["state"] == "succeeded"
    n_orders_after = conn.execute(
        "SELECT COUNT(*) AS n FROM orders WHERE customer_id='KH-001'"
        " AND order_type='upgrade'").fetchone()["n"]
    assert n_orders_before == n_orders_after, "order tạo trùng khi chạy lại"

    # Paid event lặp: lần 1 ghi được, lần 2 (cùng external_event_id) bị chặn
    o = conn.execute(
        "SELECT json_extract(r.outputs, '$.order_id') AS oid FROM action_receipts r"
        " WHERE r.case_id = ? AND r.action_type = 'hosting.order.create' LIMIT 1",
        (case_id,)).fetchone()["oid"]
    assert o
    ev = paid_event(case_id, o, amount=300_000, external_id="EXT-DUP")
    assert db.store.insert_event(ev) is True
    db.engine.resume_from_event(ev)
    assert db.store.insert_event(paid_event(case_id, o, amount=300_000,
                                           external_id="EXT-DUP")) is False, \
        "event lặp phải bị chặn"
    # Chạy lại run_due (crash/restart sau paid): site.issue KHÔNG được chạy 2 lần
    db.engine.run_due(case_id)
    n_issue_receipts = conn.execute(
        "SELECT COUNT(*) AS n FROM action_receipts"
        " WHERE action_type='hosting.site.issue' AND status='succeeded'"
        " AND json_extract(outputs, '$.order_id') = ?", (o,)).fetchone()["n"]
    assert n_issue_receipts <= 1, "cấp website bị thực hiện 2 lần cho cùng order"


# ------------------------------------------------------------ A11 conditional upgrade
def test_A11_conditional_upgrade_preserve_old_device(db):
    """Hỗ trợ QUOTA_EXCEEDED + nhánh nâng gói điều kiện (A11, A12).

    Verified: hosting.order.create có điều kiện; CHỈ chạy khi paid event hợp lệ;
    website CŨ (INST-H2) không bị mất khi nâng gói.
    """
    case_id, [g] = db.goals(
        "KH-002",
        [{"intent": "tech_support", "action": "hosting_support",
          "entities": {"instance_id": "INST-H2",
                       "order_type": "upgrade", "plan_id": "HOST-PRO",
                       "from_plan_id": "HOST-BASIC"},
          "conditions": ["diagnosis_is=QUOTA_EXCEEDED"]}],
    )
    db.engine.run_due(case_id)
    conn = db.store.connect()
    rows = _states(conn, case_id)
    # diagnosis đã đọc được -> upgrade order tạo
    assert rows.get("hosting.site.check") == "succeeded"
    assert rows.get("hosting.order.create") == "succeeded", "nhánh nâng gói phải tạo order"
    o = conn.execute(
        "SELECT r.outputs FROM action_receipts r WHERE r.case_id = ?"
        " AND r.action_type='hosting.order.create' AND r.status='succeeded'"
        " ORDER BY r.created_at DESC LIMIT 1", (case_id,)).fetchone()
    order_id = json.loads(o["outputs"])["order_id"]
    assert conn.execute(
        "SELECT amount_vnd FROM orders WHERE order_id=?", (order_id,)
    ).fetchone()["amount_vnd"] == 300_000   # PRO - BASIC
    # paid event upgrade -> Web Ops approval -> site.issue. Thanh toán demo
    # chỉ mở khóa bước duyệt, không tự mutation hosting.
    db.engine.resume_from_event(paid_event(case_id, order_id, amount=300_000))
    db.engine.run_due(case_id)
    pending = conn.execute(
        "SELECT approval_id FROM approvals WHERE case_id=? AND decision IS NULL"
        " ORDER BY created_at DESC LIMIT 1", (case_id,)).fetchone()
    assert pending is not None, "sau paid phải chờ nhân viên duyệt nâng gói"

    from src.models.v2 import DomainEvent
    approval_id = pending["approval_id"]
    db.store.decide_approval(approval_id, "approved", "nv-web")
    approval_event = DomainEvent(
        event_id=new_id("evt"), source="web_ops",
        external_event_id=new_id("ext"), type="approval.decided",
        case_id=case_id, actor="nv-web", occurred_at=db.clock.now(),
        payload={"approval_id": approval_id, "decision": "approved"},
    )
    db.store.insert_event(approval_event)
    db.engine.resume_from_event(approval_event)
    db.engine.run_due(case_id)
    n_issue = conn.execute(
        "SELECT COUNT(*) n FROM action_receipts WHERE case_id=?"
        " AND action_type='hosting.site.issue' AND status='succeeded'",
        (case_id,)).fetchone()["n"]
    assert n_issue == 1, "sau paid + duyệt phải cấp đúng 1 website"
    # website CŨ KHÔNG bị mất (giữ dữ liệu đang chạy)
    old = conn.execute(
        "SELECT instance_id, status, plan_id FROM site_instances"
        " WHERE instance_id='INST-H2'"
    ).fetchone()
    assert old is not None, "website cũ phải còn"
    assert old["plan_id"] == "HOST-PRO", "website cũ phải được nâng lên PRO"


# ------------------------------------------------------------ A12 condition false
def test_A12_condition_not_met_does_not_create_order(db):
    """Diagnosis KHÔNG phải QUOTA_EXCEEDED -> nhánh nâng gói bị SKIP, không tạo
    order (A12: false condition -> SKIPPED, không tính thành công).
    INST-H1: quota 12% -> ALREADY_ACTIVE => diagnosis_is=QUOTA_EXCEEDED là FALSE
    nên nhánh nâng gói không chạy."""
    case_id, [g] = db.goals(
        "KH-001",
        [{"intent": "tech_support", "action": "hosting_support",
          "entities": {"instance_id": "INST-H1",
                       "order_type": "upgrade", "plan_id": "HOST-PRO",
                       "from_plan_id": "HOST-BASIC"},
          "conditions": ["diagnosis_is=QUOTA_EXCEEDED"]}])
    db.engine.run_due(case_id)
    conn = db.store.connect()
    rows = _states(conn, case_id)
    assert rows["hosting.site.check"] == "succeeded"
    assert rows["hosting.order.create"] == "skipped", \
        "không được tạo order khi điều kiện false"
    n_new = conn.execute(
        "SELECT COUNT(*) n FROM orders WHERE customer_id='KH-001'"
        " AND order_type='upgrade'").fetchone()["n"]
    assert n_new == 0, "KH-001 không được tạo order nâng gói khi chưa hết quota"


# ------------------------------------------------------------ A07 + A08 missing info
def test_A07_A08_transfer_missing_then_supplement(db):
    """A07: thiếu thông tin -> waiting đúng field.
    A08: khách bổ sung -> TIẾP TỤC đúng task, không tạo lại task khác."""
    db.settings.orchestration_v2 = True
    case_id, [g] = db.goals(
        "KH-001",
        [{"intent": "tech_support", "action": "hosting_support",
          "entities": {"plan_id": "HOST-PRO"}}])
    db.engine.run_due(case_id)
    conn = db.store.connect()
    tr = conn.execute(
        "SELECT state, wait_reason FROM tasks WHERE case_id=?"
        " AND handler='hosting.site.check'", (case_id,)).fetchone()
    # KH-001 có 2 website (INST-H1, INST-H7) -> phải hỏi khách website nào
    assert tr["state"] == "waiting" and tr["wait_reason"] == "customer_info"

    # A08: khách bổ sung -> task waiting customer_info chuyển READY, chạy tiếp
    db.engine.resume_with_customer_info(case_id, g, {"instance_id": "INST-H1"})
    db.engine.run_due(case_id)
    tr2 = conn.execute(
        "SELECT state FROM tasks WHERE case_id=? AND handler='hosting.site.check'",
        (case_id,)).fetchone()
    assert tr2["state"] == "succeeded", "phải tiếp tục được sau khi khách bổ sung"
    n_tasks = conn.execute(
        "SELECT COUNT(*) n FROM tasks WHERE case_id=?", (case_id,)).fetchone()["n"]
    assert n_tasks == 4, "không được tạo lại task (V2: check, restart, check.2, postcondition)"


# ------------------------------------------------------------ A14 + A15 approval
def test_A14_A15_transfer_limit_approval(db):
    """Khôi phục dữ liệu (ghi đè) -> chờ approval (A14);
    duyệt đúng revision + args hash mới mutation (A15)."""
    case_id, [g] = db.goals(
        "KH-001",
        [{"intent": "tech_support", "action": "hosting_backup_restore",
          "entities": {"instance_id": "INST-H1"}}])
    db.engine.run_due(case_id)
    conn = db.store.connect()
    tr = conn.execute(
        "SELECT state, wait_reason FROM tasks WHERE case_id=?"
        " AND handler='hosting.backup.restore'", (case_id,)).fetchone()
    assert tr["state"] == "waiting" and tr["wait_reason"] == "approval"
    # Chưa duyệt: KHÔNG có mutation (restored_at vẫn None)
    assert conn.execute(
        "SELECT restored_at FROM site_instances WHERE instance_id='INST-H1'"
    ).fetchone()["restored_at"] is None

    # A15: duyệt đúng task + args hash + revision -> restore thực hiện
    apr = conn.execute(
        "SELECT * FROM approvals WHERE case_id = ? ORDER BY created_at DESC LIMIT 1",
        (case_id,)).fetchone()
    assert apr is not None
    db.store.decide_approval(apr["approval_id"], "approved", "supervisor.sim")
    from src.models.v2 import DomainEvent
    ev = DomainEvent(event_id=new_id("evt"), source="approval",
                     external_event_id=new_id("ext"), type="approval.decided",
                     case_id=case_id, actor="supervisor.sim",
                     occurred_at=db.clock.now(),
                     payload={"approval_id": apr["approval_id"], "decision": "approved"})
    db.store.insert_event(ev)
    db.engine.resume_from_event(ev)
    db.engine.run_due(case_id)
    assert conn.execute(
        "SELECT restored_at FROM site_instances WHERE instance_id='INST-H1'"
    ).fetchone()["restored_at"] is not None, "đã duyệt -> restore thực hiện"


def test_A15_stale_approval_does_not_apply(db):
    """A15 (vế 2): approval gắn args CŨ không áp cho args ĐÃ ĐỔI."""
    case_id, [g] = db.goals(
        "KH-001",
        [{"intent": "tech_support", "action": "hosting_backup_restore",
          "entities": {"instance_id": "INST-H1"}}])
    db.engine.run_due(case_id)
    conn = db.store.connect()
    apr = conn.execute(
        "SELECT * FROM approvals WHERE case_id = ? ORDER BY created_at DESC LIMIT 1",
        (case_id,)).fetchone()
    assert apr is not None
    # Đổi args (khách đổi ý sang bản backup KHÁC) -> approval cũ KHÔNG hợp.
    # Approval (tạo ở bước trên) gắn với backup do task backup.take sinh ra
    # (bản không phải seed). Để "stale", ta đổi sang bản seed bkp-seed-h1
    # (khác hẳn) -> hash không khớp -> approval cũ không dùng được.
    db.engine.resume_with_customer_info(case_id, g, {"backup_id": "bkp-seed-h1"})
    db.store.decide_approval(apr["approval_id"], "approved", "supervisor.sim")
    from src.models.v2 import DomainEvent
    ev = DomainEvent(event_id=new_id("evt"), source="approval",
                     external_event_id=new_id("ext"), type="approval.decided",
                     case_id=case_id, actor="supervisor.sim",
                     occurred_at=db.clock.now(), payload={"decision": "approved"})
    db.store.insert_event(ev)
    db.engine.resume_from_event(ev)
    db.engine.run_due(case_id)
    # INST-H1 (args của approval) KHÔNG được khôi phục
    assert conn.execute(
        "SELECT restored_at FROM site_instances WHERE instance_id='INST-H1'"
    ).fetchone()["restored_at"] is None, "args cũ không được dùng"
    # Không có website nào bị khôi phục
    assert conn.execute(
        "SELECT COUNT(*) n FROM site_instances WHERE restored_at IS NOT NULL"
    ).fetchone()["n"] == 0
    tr = conn.execute(
        "SELECT state, wait_reason FROM tasks WHERE case_id=?"
        " AND handler='hosting.backup.restore'", (case_id,)).fetchone()
    assert tr["state"] == "waiting" and tr["wait_reason"] == "approval"

# ------------------------------------------------------------ V2 safety regression

def test_v2_rejected_approval_closes_restore_without_mutation(db):
    """Từ chối approval phải đóng restore, không chạy handler/ghi đè."""
    case_id, [g] = db.goals(
        "KH-001",
        [{"intent": "tech_support", "action": "hosting_backup_restore",
          "entities": {"instance_id": "INST-H1"}}])
    db.settings.orchestration_v2 = True
    db.engine.run_due(case_id)
    conn = db.store.connect()
    approval = conn.execute(
        "SELECT approval_id FROM approvals WHERE case_id=?", (case_id,)
    ).fetchone()
    assert approval is not None
    db.store.decide_approval(approval["approval_id"], "rejected", "nv-web")
    from src.models.v2 import DomainEvent
    ev = DomainEvent(
        event_id=new_id("evt"), source="web_approval",
        external_event_id=new_id("ext"), type="approval.decided",
        case_id=case_id, actor="nv-web", occurred_at=db.clock.now(),
        payload={"approval_id": approval["approval_id"], "decision": "rejected"},
    )
    db.store.insert_event(ev)
    db.engine.resume_from_event(ev)
    db.engine.run_due(case_id)
    restore = conn.execute(
        "SELECT state FROM tasks WHERE case_id=? AND handler='hosting.backup.restore'",
        (case_id,),
    ).fetchone()
    assert restore["state"] == "rejected"
    assert conn.execute(
        "SELECT restored_at FROM site_instances WHERE instance_id='INST-H1'"
    ).fetchone()["restored_at"] is None


def test_mail_explicit_restart_not_quota_gated(db):
    """Nêu restart rõ ràng không bị plan_id gắn nhầm gate QUOTA."""
    from pathlib import Path
    from src.seed_hosting import seed_hosting
    from src.services.inbox import EmailMessage, MockInbox
    from src.services.mail_pipeline import MailProcessor
    seed_hosting(db.store, now=db.clock.now())
    db.settings.orchestration_v2 = True
    inbox = MockInbox()
    mp = MailProcessor(db.store, db.engine, inbox, skills_dir=Path("data/skills"))
    msg = EmailMessage(
        msg_id="explicit-restart-no-quota-gate", sender="minhanh@example.vn",
        subject="Restart shop-minh-vps.vn",
        body="Website shop-minh-vps.vn đang không chạy, vui lòng khởi động lại.",
    )
    inbox.enqueue(msg)
    rec = mp.process_one(msg)
    task = db.store.connect().execute(
        "SELECT state, condition FROM tasks WHERE case_id=?"
        " AND handler='hosting.service.restart'", (rec.case_id,)
    ).fetchone()
    assert task["condition"] is None
    assert task["state"] == "failed"

# ------------------------------------------------------------ V2 global worker re-arm

def test_global_run_due_rearms_sla_waiting_task(db):
    """Bug thật (agent chạy thật): worker toàn cục (run_due(None)) phải
    re-arm task WAITING có next_attempt_at đã tới hạn (hết cửa sổ SLA).
    Nếu scope theo 'case_id = NULL' (bug cũ) -> agent kẹt tại chờ SLA."""
    from src.seed_hosting import seed_hosting
    seed_hosting(db.store, now=db.clock.now())
    db.settings.orchestration_v2 = True
    case_id, [g] = db.goals(
        "KH-001",
        [{"intent": "tech_support", "action": "hosting_service_restart",
          "entities": {"instance_id": "INST-H1"}}])
    db.engine.run_due(case_id)
    conn = db.store.connect()
    row = conn.execute(
        "SELECT state, next_attempt_at FROM tasks WHERE case_id=?"
        " AND handler='hosting.service.restart'", (case_id,)).fetchone()
    assert row["state"] == "waiting" and row["next_attempt_at"], \
        f"restart phải CHờ SLA: {dict(row)}"
    # Clock vượt qua cửa sổ SLA -> tick toàn cục (không truyền case_id)
    db.clock.advance(6 * 60)
    db.engine.run_due()
    row2 = conn.execute(
        "SELECT state FROM tasks WHERE case_id=? AND handler='hosting.service.restart'",
        (case_id,)).fetchone()
    assert row2["state"] == "succeeded"
    v = conn.execute(
        "SELECT outputs FROM action_receipts WHERE case_id=?"
        " AND action_type='hosting.postcondition.verify'", (case_id,)).fetchone()
    import json
    assert v and json.loads(v["outputs"]).get("verdict") == "SUCCESS"
    assert conn.execute(
        "SELECT status FROM site_instances WHERE instance_id='INST-H1'"
    ).fetchone()["status"] == "active"
