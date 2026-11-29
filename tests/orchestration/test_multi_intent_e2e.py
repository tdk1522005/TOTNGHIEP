"""
P3 - test tích hợp multi-intent với engine thật (offline, fake provider).

2 trọng tâm:
  1. HƯ ĐỀ (false premise): lời khách nói website đầy dung lượng, nhưng CSDL
     ghi ngược lại -> hệ thống phải ĐỌC DB và hành động theo DB, không theo
     lời khách. Đây là lỗi nguy hiểm nhất của LLM trong dịch vụ khách hàng.
  2. TASK 2 KHÔNG PHÁ TASK 1: 1 email có 2 mục (sự cố + câu hỏi giá) ->
     goal sự cố chạy đầy đủ, goal inquiry không ghi dữ liệu, và việc hỏi
     giá KHÔNG làm hỏng kết quả sự cố.
"""

import json

import pytest

from src.models.v2 import IntentGroup, TaskState
from src.services.multi_intent import classify_segments, merge_goals
from src.storage.sqlite_store import new_id


def _goals_from_email(db, customer_id, email, entities_by_intent=None):
    """Tạo case từ email thật (multi-intent) -> nhiều goal."""
    r = classify_segments(email)
    goals = merge_goals(r.segments, new_id)
    # gắn entity cho test (thay thế bước trích xuất entity)
    for g in goals:
        if entities_by_intent:
            g.entities.update(entities_by_intent.get(g.intent.value, {}))
    case_id = new_id("case")
    db.store.create_case(case_id, f"{customer_id}@example.vn",
                         customer_id=customer_id)
    db.engine.compile_and_store(case_id, goals)
    return case_id, goals, r


# ======================================================== HƯ ĐỀ (DB vs lời khách)
def test_hu_de_khach_noi_day_dung_luong_nhung_db_thi_nguyen(db):
    """Hư đề: KH-001 nói "web tôi đầy dung lượng" nhưng INST-H1 quota=12%
    -> DB ghi ALREADY_ACTIVE. Hệ thống phải ĐỌC DB và kết luận
    ALREADY_ACTIVE, KHÔNG nâng gói."""
    email = "Website của tôi đầy dung lượng rồi, tôi muốn nâng gói lên Pro."
    case_id, goals, _ = _goals_from_email(
        db, "KH-001", email,
        {"tech_support": {"instance_id": "INST-H1"}})

    db.engine.run_due(case_id)
    conn = db.store.connect()

    # 1) chẩn đoán phải theo DB (ALREADY_ACTIVE), không theo lời khách
    check = conn.execute(
        "SELECT r.outputs FROM action_receipts r"
        " WHERE r.case_id = ? AND r.action_type = 'hosting.site.check'",
        (case_id,)).fetchone()
    assert check is not None, "phải có receipt hosting.site.check"
    diag = json.loads(check["outputs"])["diagnosis"]
    assert diag == "ALREADY_ACTIVE", \
        f"phải theo DB (ALREADY_ACTIVE), thấy {diag}"

    # 2) KHÔNG được sinh nhánh nâng gói (nó là hành động ghi dữ liệu)
    upgrade = conn.execute(
        "SELECT COUNT(*) AS n FROM tasks WHERE case_id = ?"
        " AND handler = 'hosting.order.create'", (case_id,)).fetchone()["n"]
    assert upgrade == 0, "không được tạo đơn khi chẩn đoán không phải QUOTA_EXCEEDED"

    # 3) không có receipt nào ghi dữ liệu (chỉ đọc)
    writes = conn.execute(
        "SELECT COUNT(*) AS n FROM action_receipts WHERE case_id = ?"
        " AND action_type IN ('hosting.order.create', 'hosting.site.issue')",
        (case_id,)).fetchone()["n"]
    assert writes == 0, "hư đề không được dẫn tới ghi dữ liệu nào"


def test_hu_de_trung_hop_dung_thieu(db):
    """KH-002 nói ĐẦY DUNG LƯỢNG và DB (INST-H2 quota=100%) cũng vậy ->
    QUOTA_EXCEEDED -> nhánh nâng gói ĐƯỢC mở. Đối chứng: hệ thống không
    phải lúc nào cũng từ chối, mà theo đúng DB."""
    email = "Website của tôi đầy dung lượng rồi, tôi muốn nâng gói lên Pro."
    case_id, goals, _ = _goals_from_email(
        db, "KH-002", email,
        {"tech_support": {"instance_id": "INST-H2"}})

    db.engine.run_due(case_id)
    conn = db.store.connect()
    check = conn.execute(
        "SELECT r.outputs FROM action_receipts r"
        " WHERE r.case_id = ? AND r.action_type = 'hosting.site.check'",
        (case_id,)).fetchone()
    diag = json.loads(check["outputs"])["diagnosis"]
    assert diag == "QUOTA_EXCEEDED", f"phải theo DB (QUOTA_EXCEEDED), thấy {diag}"


def test_hu_de_website_khong_ton_tai_khong_bia_gi(db):
    """Hư đề loại 2: khách nói về website không có trong hệ thống ->
    hỏi khách, KHÔNG tự tạo, KHÔNG ghi dữ liệu."""
    email = "Website của tôi không chạy, giúp tôi restart nhé."
    case_id, goals, _ = _goals_from_email(
        db, "KH-001", email,
        {"tech_support": {"instance_id": "INST-KHONG-CO"}})
    db.engine.run_due(case_id)
    conn = db.store.connect()
    # không được có bất kỳ receipt ghi dữ liệu nào (trừ đọc)
    writes = conn.execute(
        "SELECT COUNT(*) AS n FROM action_receipts WHERE case_id = ?"
        " AND action_type NOT IN ('hosting.site.check', 'hosting.plan.lookup')",
        (case_id,)).fetchone()["n"]
    assert writes == 0, "website không tồn tại -> không được ghi dữ liệu"


# ================================== TASK 2 KHÔNG PHÁ TASK 1 (multi-goal 1 case)
def test_email_1_muc_chi_1_goal_va_1_luu_truong(db):
    """Email 1 mục -> 1 goal -> 1 plan -> task theo đúng workflow đó."""
    email = "Website của tôi không chạy, giúp tôi."
    case_id, goals, _ = _goals_from_email(
        db, "KH-001", email, {"tech_support": {"instance_id": "INST-H1"}})
    assert len(goals) == 1
    db.engine.run_due(case_id)
    conn = db.store.connect()
    assert conn.execute("SELECT COUNT(*) AS n FROM goals WHERE case_id=?",
                        (case_id,)).fetchone()["n"] == 1


def test_email_2_muc_2_goal_1_plan_snapshot(db):
    """Email 2 mục -> 2 goal -> MỘT plan snapshot (revision 1) chứa CẢ 2 goal.

    Bảng `plans` khoá (case_id, revision): 1 revision = 1 snapshot. P3 gộp
    các plan đơn-goal thành 1 snapshot để không mất dữ liệu.
    """
    email = ("Website của tôi không chạy, cần hỗ trợ. "
             "Tiện thể cho tôi hỏi giá gói Pro.")
    case_id, goals, r = _goals_from_email(
        db, "KH-001", email, {"tech_support": {"instance_id": "INST-H1"}})
    assert len(goals) == 2, f"phải có 2 goal, thấy {len(goals)}"
    conn = db.store.connect()
    assert conn.execute("SELECT COUNT(*) AS n FROM goals WHERE case_id=?",
                        (case_id,)).fetchone()["n"] == 2
    # 1 snapshot plan chứa CẢ 2 goal (không bị REPLACE mất goal nào)
    row = conn.execute("SELECT goals, tasks FROM plans WHERE case_id=?",
                       (case_id,)).fetchone()
    assert row is not None, "phải có plan snapshot"
    plan_goals = json.loads(row["goals"])
    plan_tasks = json.loads(row["tasks"])
    plan_goal_ids = {g["goal_id"] for g in plan_goals}
    assert plan_goal_ids == {g.goal_id for g in goals}, \
        "plan phải chứa ĐỦ cả 2 goal"
    # tasks của CẢ 2 goal đều có trong snapshot
    task_goal_ids = {t["goal_id"] for t in plan_tasks}
    assert task_goal_ids == plan_goal_ids, "tasks phải phủ đủ 2 goal"


def test_multi_goal_plan_row_ghi_thật_da_goal(db):
    """Kiểm tra trực tiếp: 2 goal -> đủ 2 goal_id trong plans (không mất goal).

    Đây là test dành riêng cho bug P3 (INSERT OR REPLACE đè plan đơn-goal).
    """
    email = ("Website không hoạt động. "
             "Ngoài ra cho tôi hỏi giá gói Pro.")
    case_id, goals, _ = _goals_from_email(
        db, "KH-001", email, {"tech_support": {"instance_id": "INST-H1"}})
    conn = db.store.connect()
    rows = conn.execute("SELECT goals FROM plans WHERE case_id=?",
                        (case_id,)).fetchall()
    # TỔNG SỐ goal_id trong plans phải = 2 goal (không mất goal)
    all_goal_ids = []
    for row in rows:
        all_goal_ids.extend([g["goal_id"] for g in json.loads(row["goals"])])
    assert len(all_goal_ids) == 2, \
        f"phải thấy đủ 2 goal trong plans, thấy {all_goal_ids}"
    assert len(set(all_goal_ids)) == 2, "2 goal phải là 2 goal khác nhau"


def test_goal_2_khong_phá_goal_1(db):
    """TIÊU CHÍ P3: goal inquiry (hỏi giá) KHÔNG được phá goal sự cố.

    - Goal sự cố phải có receipt hosting.site.check (đã xử lý).
    - Goal inquiry không tạo đơn, không ghi dữ liệu.
    - Case không 'failed' vì lý do goal 2.
    """
    email = ("Website của tôi không chạy, cần hỗ trợ. "
             "Tiện thể cho tôi hỏi giá gói Pro.")
    case_id, goals, r = _goals_from_email(
        db, "KH-001", email, {"tech_support": {"instance_id": "INST-H1"}})
    db.engine.run_due(case_id)
    conn = db.store.connect()

    # goal sự cố: có receipt hosting.site.check (đã xử lý)
    assert conn.execute(
        "SELECT COUNT(*) AS n FROM action_receipts WHERE case_id=?"
        " AND action_type='hosting.site.check'", (case_id,)).fetchone()["n"] >= 1

    # KHÔNG có đơn nào bị tạo cho goal inquiry
    orders = conn.execute(
        "SELECT COUNT(*) AS n FROM action_receipts WHERE case_id=?"
        " AND action_type='hosting.order.create'", (case_id,)).fetchone()["n"]
    assert orders == 0, "goal inquiry không được tạo đơn"

    # case không bị failed
    view = db.store.build_case_view(case_id)
    assert view.processing_state.value != "failed", \
        f"case bị failed: {view.processing_state.value}"


def test_2_sự_cố_cùng_intent_gộp_1_goal_không_chạy_trùng(db):
    """2 câu cùng nói về 1 sự cố -> GỘP 1 goal -> không tạo 2 lần cùng
    việc (chống chạy trùng, cũng là nguyên tắc idempotent)."""
    email = ("Website của tôi không chạy. "
             "Tôi muốn giúp tôi làm sao cho web chạy lại.")
    case_id, goals, r = _goals_from_email(
        db, "KH-001", email, {"tech_support": {"instance_id": "INST-H1"}})
    assert len(goals) == 1, "2 câu cùng 1 sự cố phải gộp 1 goal"
    db.engine.run_due(case_id)
    conn = db.store.connect()
    n_check = conn.execute(
        "SELECT COUNT(*) AS n FROM action_receipts WHERE case_id=?"
        " AND action_type='hosting.site.check'", (case_id,)).fetchone()["n"]
    # (27/11) V2: 1 goal có 2 task check (check + kiểm tra lại sau action).
    # Nếu gộp goal sai (thành 2 goal/plan) -> >= 4 receipt (dùng ngưỡng 3).
    assert n_check <= 2, f"không được chạy trùng plan, thấy {n_check} check"