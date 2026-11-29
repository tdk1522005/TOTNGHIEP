"""
Harness THỬ THỦ CÔNG các trường hợp Orchestration V2 (E2E qua MailProcessor).

Mục đích: 1 lệnh -> chạy 8 case từ email khách -> plan -> chạy engine ->
verify/escalation/approval -> email trả về. In bảng PASS/FAIL + email mẫu
để bạn rà tay trước khi làm web.

Cách chạy (từ thư mục gốc dự án):
    python -m scripts.orchestration_case_test
    python -m scripts.orchestration_case_test C1 C3      # chỉ chạy case chọn
"""
from __future__ import annotations
import os
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.clock import Clock
from src.config import Settings
from src.models.v2 import DomainEvent
from src.seed import seed
from src.seed_hosting import seed_hosting
from src.services.inbox import EmailMessage, MockInbox
from src.services.mail_pipeline import MailProcessor
from src.storage.sqlite_store import SQLiteStore, new_id
from src.workflows.engine import OrchestrationEngine

FIXED_NOW = "2026-11-05T00:00:00Z"


@dataclass
class CaseResult:
    name: str
    title: str
    checks: List[Tuple[str, bool]] = field(default_factory=list)
    notes: List[str] = field(default_factory=list)
    email: str = ""
    case_id: str = ""

    @property
    def ok(self) -> bool:
        return all(ok for _, ok in self.checks)

    def add(self, label: str, ok: bool) -> None:
        self.checks.append((label, ok))


def _new_env(v2: bool):
    """DB tạm; DATN_HARNESS_DB = bản sao (copy) của DB demo thật vừa reset.

    Mỗi ca copy riêng DB demo vào thư mục temp -> cách ly các ca khỏi nhau
    (C1/C3 không làm nhiễm C4/C5), giữ nguyên seeding hosting thật, và KHÔNG
    đụng DB demo thật (demo.db vẫn sạch cho buổi test email).
    Không set DATN_HARNESS_DB -> giữ hành vi cũ (temp DB + seed từ đầu).
    """
    tmp = tempfile.TemporaryDirectory(prefix="case_")
    db_path = Path(tmp.name) / "case.db"
    source_db = os.environ.get("DATN_HARNESS_DB", "").strip()
    if source_db:
        shutil.copyfile(source_db, db_path)
    clock = Clock(mode="fixed", fixed_now=FIXED_NOW)
    settings = Settings(db_path=db_path, clock_mode="fixed", llm_provider="fake",
                        environment="simulation", orchestration_v2=v2)
    store = SQLiteStore(db_path, clock)
    store.migrate()
    if not source_db:
        seed(store, now=clock.now())
        seed_hosting(store, now=clock.now())
    engine = OrchestrationEngine(store, clock, settings)
    inbox = MockInbox()
    mp = MailProcessor(store, engine, inbox, skills_dir=Path("data/skills"))
    return tmp, clock, store, engine, mp


def _email(mp, clock, sender, subject, body, tag):
    msg = EmailMessage(msg_id=new_id("msg"), sender=sender, subject=subject,
                       body=body, received_at=clock.now().isoformat())
    mp.inbox.enqueue(msg)
    return mp.process_one(msg)


def _tasks(store, case_id):
    return [dict(r) for r in store.get_tasks(case_id)]


def _receipt(store, case_id, action_type):
    row = store.connect().execute(
        "SELECT outputs FROM action_receipts WHERE case_id=? AND action_type=?"
        " AND status='succeeded' ORDER BY created_at DESC LIMIT 1",
        (case_id, action_type)).fetchone()
    import json
    return json.loads(row["outputs"]) if row else None


# --------------------------------------------------------------- cases
def C1_restart_success(v2=True, label="C1"):
    """C1: 'khởi động lại shop-minh.vn' -> restart -> chờ SLA -> verify SUCCESS."""
    r = CaseResult(label, "Restart + chờ SLA + hậu kiểm (thành công)")
    tmp, clock, store, engine, mp = _new_env(v2)
    rec = _email(mp, clock, "minhanh@example.vn", "Không vào được shop-minh.vn",
                 "Website shop-minh.vn đang không chạy, vui lòng khởi động lại.", "c1")
    r.case_id = rec.case_id or ""
    r.email = rec.email
    tasks = _tasks(store, rec.case_id)
    r.add("case tạo được, goal = 1", rec.status == "processed" and rec.goals == 1)
    if v2:
        # task_id dùng uuid4 và created_at cùng mốc nên ORDER BY không biểu
        # thị DAG order; assert presence, còn depends_on là thứ tự thật.
        r.add("plan có task hậu kiểm (verify)",
              "hosting.postcondition.verify" in [t["handler"] for t in tasks])
    # restart đang chờ SLA
    rw = [t for t in tasks if t["handler"] == "hosting.service.restart"][0]
    r.add("restart CHỜ SLA (state=waiting, có mốc)",
          rw["state"] == "waiting" and rw["next_attempt_at"])
    r.add("email báo 'chờ cửa sổ SLA' (grounded)",
          "chờ cửa sổ SLA" in rec.email and "Kế hoạch xử lý" in rec.email)
    # đến hạn -> settle -> check lại -> verify
    clock.advance(6 * 60)
    engine.run_due(rec.case_id)
    v = _receipt(store, rec.case_id, "hosting.postcondition.verify")
    if v2:
        r.add("sau SLA: verify verdict = SUCCESS", bool(v and v.get("verdict") == "SUCCESS"))
        inst = store.connect().execute(
            "SELECT status FROM site_instances WHERE instance_id='INST-H1'").fetchone()
        r.add("website thực sự active", inst["status"] == "active")
    view = store.build_case_view(rec.case_id)
    r.add("case hoàn tất (completed)", view.processing_state.value == "completed")
    r.notes.append(f"case_id={r.case_id}; verify={v and v.get('verdict')}")
    r._tmp = tmp
    r._store = store
    r._clock = clock
    return r


def C2_upgrade_quota(v2=True, label="C2"):
    """C2: 'hết dung lượng shop-chau.vn' -> chẩn đoán -> đơn nâng gói ->
    thanh toán -> cấp site -> (V2) hậu kiểm."""
    r = CaseResult(label, "Chẩn đoán dung lượng + nâng gói (chờ thanh toán)")
    tmp, clock, store, engine, mp = _new_env(v2)
    rec = _email(mp, clock, "baochau@example.vn", "Web đầy dung lượng",
                 "Website shop-chau.vn báo hết dung lượng, tôi muốn nâng gói lên Pro.", "c2")
    r.case_id = rec.case_id or ""
    r.email = rec.email
    r.add("goal = 1 (gộp 1 sự cố)", rec.status == "processed" and rec.goals == 1)
    out = _receipt(store, r.case_id, "hosting.order.create")
    r.add("tạo đơn nâng gói (chờ thanh toán)", out is not None)
    state = store.connect().execute(
        "SELECT state FROM tasks WHERE case_id=? AND handler='hosting.site.issue'",
        (r.case_id,)).fetchone()
    r.add("cấp site đang CHỜ đơn", state["state"] in ("waiting", "pending"))
    # thanh toán (sự kiện) -> chạy tiếp
    order_id = out["order_id"]
    amount = store.get_order(order_id)["amount_vnd"]
    ev = DomainEvent(event_id=new_id("evt"), source="payment_simulator",
                     external_event_id="EXT-C2", type="payment.paid",
                     case_id=r.case_id, actor="payment_simulator",
                     occurred_at=clock.now(),
                     payload={"order_id": order_id, "amount_vnd": amount,
                              "currency": "VND", "transaction_id": "TXN-C2"})
    store.insert_event(ev)
    engine.resume_from_event(ev)
    engine.run_due(r.case_id)
    issued = _receipt(store, r.case_id, "hosting.site.issue")
    r.add("sau thanh toán: site được cấp/nâng", issued is not None)
    # Nhánh support vẫn có restart + SLA; payment chỉ mở khóa site.issue.
    # Phải chạy worker sau khi cửa sổ SLA kết thúc mới có hậu kiểm.
    if v2:
        clock.advance(6 * 60)
        engine.run_due(r.case_id)
    v = _receipt(store, r.case_id, "hosting.postcondition.verify")
    if v2:
        r.add("hậu kiểm verdict = SUCCESS", bool(v and v.get("verdict") == "SUCCESS"))
        r.add("website thực sự active", bool(store.connect().execute(
            "SELECT status FROM site_instances WHERE domain='shop-chau.vn'"
        ).fetchone()["status"] == "active"))
    else:
        v = None
    r.notes.append(f"đơn={order_id}; nâng gói={issued and issued.get('instance_id')}")
    r._tmp, r._store, r._clock = tmp, store, clock
    return r


def C3_restore_approval(v2=True, label="C3"):
    """C3: 'khôi phục shop-minh.vn' -> SAO LƯU + khôi phục CHỜ DUYỆT ->
    nhân viên DUYỆT -> restore -> hậu kiểm."""
    r = CaseResult(label, "Khôi phục dữ liệu + phê duyệt + hậu kiểm")
    tmp, clock, store, engine, mp = _new_env(v2)
    rec = _email(mp, clock, "minhanh@example.vn", "Khôi phục shop-minh.vn",
                 "Vui lòng khôi phục dữ liệu cho shop-minh.vn từ bản sao lưu.", "c3")
    r.case_id = rec.case_id or ""
    r.email = rec.email
    r.add("case tạo, goal = 1", rec.goals == 1)
    r.add("email báo CHỜ DUYỆT (grounded)",
          "chờ người có thẩm quyền phê duyệt" in rec.email)
    appr = store.connect().execute(
        "SELECT approval_id, plan_revision, arguments_hash FROM approvals"
        " WHERE case_id=?", (r.case_id,)).fetchone()
    r.add("tạo approval (revision + args hash)", appr is not None)
    # chưa duyệt -> chưa được ghi đè
    inst = store.connect().execute(
        "SELECT restored_at FROM site_instances WHERE instance_id='INST-H1'").fetchone()
    r.add("chưa duyệt: KHÔNG ghi đè dữ liệu", inst["restored_at"] is None)
    # nhân viên DUYỆT (sau này = nút trên web)
    store.decide_approval(appr["approval_id"], "approved", "nv-web")
    ev = DomainEvent(event_id=new_id("evt"), source="approver",
                     external_event_id="EXT-C3", type="approval.decided",
                     case_id=r.case_id, actor="nv-web",
                     occurred_at=clock.now(),
                     payload={"approval_id": appr["approval_id"], "decision": "approved"})
    store.insert_event(ev)
    engine.resume_from_event(ev)
    engine.run_due(r.case_id)
    rest = _receipt(store, r.case_id, "hosting.backup.restore")
    v = _receipt(store, r.case_id, "hosting.postcondition.verify")
    r.add("sau duyệt: restore SUCCEEDED", rest is not None)
    if v2:
        r.add("hậu kiểm verdict = SUCCESS", bool(v and v.get("verdict") == "SUCCESS"))
    r.notes.append(f"approval={appr and appr['approval_id']}; verdict={v and v.get('verdict')}")
    r._tmp, r._store, r._clock = tmp, store, clock
    return r


def C4_restore_rejected(v2=True, label="C4"):
    """C4: restore nhưng nhân viên TỪ CHỐI -> task rejected, 0 mutation,
    email không bịa 'đã khôi phục'."""
    r = CaseResult(label, "Từ chối phê duyệt (an toàn, không mutation)")
    tmp, clock, store, engine, mp = _new_env(v2)
    rec = _email(mp, clock, "minhanh@example.vn", "Khôi phục shop-minh.vn",
                 "Vui lòng khôi phục dữ liệu cho shop-minh.vn từ bản sao lưu.", "c4")
    r.case_id = rec.case_id or ""
    appr = store.connect().execute(
        "SELECT approval_id FROM approvals WHERE case_id=?", (r.case_id,)).fetchone()
    store.decide_approval(appr["approval_id"], "rejected", "nv-web")
    ev = DomainEvent(event_id=new_id("evt"), source="approver",
                     external_event_id="EXT-C4", type="approval.decided",
                     case_id=r.case_id, actor="nv-web",
                     occurred_at=clock.now(),
                     payload={"approval_id": appr["approval_id"], "decision": "rejected"})
    store.insert_event(ev)
    engine.resume_from_event(ev)
    engine.run_due(r.case_id)
    row = store.connect().execute(
        "SELECT state FROM tasks WHERE case_id=? AND handler='hosting.backup.restore'",
        (r.case_id,)).fetchone()
    inst = store.connect().execute(
        "SELECT restored_at FROM site_instances WHERE instance_id='INST-H1'").fetchone()
    # Approval rejection hiện được engine đóng ở task gốc; các task phụ thuộc
    # bị từ chối theo dependency khi worker chạy tiếp.
    r.add("restore bị từ chối (rejected hoặc dependency-rejected)",
          row["state"] in ("rejected", "cancelled"))
    r.add("KHÔNG ghi đè dữ liệu (0 mutation)", inst["restored_at"] is None)
    r.add("không có escalation (từ chối = quyết định, không phải lỗi)",
          len(store.open_escalations(r.case_id)) == 0)
    r.notes.append("email khi này: 'đang được xử lý' (không bịa kết quả)")
    r._tmp, r._store, r._clock = tmp, store, clock
    return r


def C5_restart_cooldown(v2=True, label="C5"):
    """C5: restart web vừa restart (cooldown 24h) -> THẤT BẠI CHÍN MUỘN
    (terminal) -> email sự cố kỹ thuật, KHÔNG retry vô tận."""
    r = CaseResult(label, "Restart thất bại (cooldown) -> email sự cố")
    tmp, clock, store, engine, mp = _new_env(v2)
    rec = _email(mp, clock, "minhanh@example.vn", "Không chạy shop-minh-vps.vn",
                 "Website shop-minh-vps.vn đang không chạy, vui lòng khởi động lại.", "c5")
    r.case_id = rec.case_id or ""
    row = store.connect().execute(
        "SELECT state, wait_detail FROM tasks WHERE case_id=?"
        " AND handler='hosting.service.restart'", (r.case_id,)).fetchone()
    r.add("restart THẤT BẠI (cooldown 24h)",
          row["state"] == "failed" and "COOLDOWN" in (row["wait_detail"] or ""))
    r.add("task/email giữ mã lỗi, không bịa thành công",
          "RESTART_COOLDOWN_ACTIVE" in (row["wait_detail"] or "")
          and "đã khởi động lại" not in rec.email.lower())
    r.notes.append(f"wait_detail={row['wait_detail']}")
    r._tmp, r._store, r._clock = tmp, store, clock
    return r


def C6_out_of_scope(v2=True, label="C6"):
    """C6: email ngoài phạm vi (hóa đơn) -> email OOT + ESCALATION có trace."""
    r = CaseResult(label, "Ngoài phạm vi (OOT) + escalation")
    tmp, clock, store, engine, mp = _new_env(v2)
    rec = _email(mp, clock, "minhanh@example.vn", "Hóa đơn VAT",
                 "Vui lòng xuất hóa đơn VAT cho giao dịch tháng này, cảm ơn.", "c6")
    r.case_id = rec.case_id or ""
    r.email = rec.email
    esc = store.open_escalations(r.case_id) if r.case_id else []
    r.add("email OOT ('ngoài phạm vi... chuyển bộ phận')",
          "ngoài phạm vi" in (rec.email or ""))
    r.add("escalation OUT_OF_SCOPE có trace",
          any(e["reason_code"] == "OUT_OF_SCOPE" for e in esc))
    r.notes.append(f"escalations={[e['reason_code'] for e in esc]}")
    r._tmp, r._store, r._clock = tmp, store, clock
    return r


def C7_missing_domain_then_reply(v2=True, label="C7"):
    """C7 (2 email): email 1 KHÔNG nêu website (khách có 2 web) ->
    HỎI KHÁCH chọn website nào (chờ customer_info, không đoán).
    Email 2 (khách nêu rõ + yêu cầu restart) -> CASE MỚI (1 email = 1 case),
    restart thành công + (V2) hậu kiểm SUCCESS."""
    r = CaseResult(label, "Thiếu thông tin -> hỏi lại -> bổ sung (2 email)")
    tmp, clock, store, engine, mp = _new_env(v2)
    # email 1: khách Minh Anh có 2 website (INST-H1, INST-H7) nhưng không
    # nêu domain -> hệ thống CHỜ khách chỉ rõ (SOP bước 1, không đoán).
    rec1 = _email(mp, clock, "minhanh@example.vn", "Web bị lỗi",
                  "Website của tôi đang bị lỗi, không vào được, mong kiểm tra.", "c7a")
    r.add("email 1: CHỜ thông tin khách (không đoán web)",
          rec1.state == "waiting" and "khách có nhiều website" in
          (rec1.email or "").lower())
    inst1 = rec1.case_id
    # email 2: khách nêu rõ domain + yêu cầu restart rõ ràng -> case MỚI.
    rec2 = _email(mp, clock, "minhanh@example.vn", "Cụ thể hơn",
                  "Cụ thể là website shop-minh.vn, vui lòng khởi động lại.", "c7b")
    r.add("email 2: case MỚI (1 email = 1 case, không gộp)",
          rec2.case_id and rec2.case_id != inst1)
    r.case_id = rec2.case_id or ""
    r.email = rec2.email
    tasks2 = _tasks(store, r.case_id)
    rw = [t for t in tasks2 if t["handler"] == "hosting.service.restart"][0]
    r.add("email 2: restart chờ SLA", rw["state"] == "waiting")
    if v2:
        clock.advance(6 * 60)
        engine.run_due(r.case_id)
        v = _receipt(store, r.case_id, "hosting.postcondition.verify")
        r.add("sau SLA: hậu kiểm SUCCESS", bool(v and v.get("verdict") == "SUCCESS"))
    r.notes.append(
        f"case1={inst1} (chờ khách chọn website); case2={r.case_id}; "
        f"task2={[t['state'] for t in _tasks(store, r.case_id)]}")
    esc = store.open_escalations(r.case_id) if r.case_id else []
    r.add("không có escalation khi hậu kiểm thành công", not esc)
    r._tmp, r._store, r._clock = tmp, store, clock
    return r


def C8_v1_ablation(label="C8"):
    """C8: cùng email C1 nhưng V1 (không verify) -> 3 task, không hậu kiểm.
    Dùng để SO SÁNH (ablation): V1 'báo thành công' ngay, V2 có bằng chứng."""
    r = CaseResult(label, "ĐỐI CHIẾU V1 (không hậu kiểm) - cùng email C1")
    tmp, clock, store, engine, mp = _new_env(False)
    rec = _email(mp, clock, "minhanh@example.vn", "Không vào được shop-minh.vn",
                 "Website shop-minh.vn đang không chạy, vui lòng khởi động lại.", "c8")
    r.case_id = rec.case_id or ""
    handlers = [t["handler"] for t in _tasks(store, rec.case_id)]
    r.add("V1: plan 3 task (không verify)",
          len(handlers) == 3 and "hosting.postcondition.verify" not in handlers)
    r.add("V1: KHÔNG có receipt hậu kiểm",
          _receipt(store, rec.case_id, "hosting.postcondition.verify") is None)
    r.notes.append("V1 báo 'sẽ theo dõi' - không có verdict (đây là điểm V2 hơn)")
    r._tmp, r._store, r._clock = tmp, store, clock
    return r


def C9_wrong_owner(v2=True, label="C9"):
    r = CaseResult(label, "Sai chủ domain: không lộ dữ liệu, không mutation")
    tmp, clock, store, engine, mp = _new_env(v2)
    rec = _email(mp, clock, "minhanh@example.vn", "Web lỗi",
                 "shop-chau.vn không chạy, vui lòng khởi động lại.", "c9")
    r.case_id = rec.case_id or ""
    tasks = _tasks(store, r.case_id)
    inst = store.connect().execute("SELECT status FROM site_instances WHERE instance_id='INST-H2'").fetchone()
    r.add("foreign domain không gắn instance", not any(t["handler"] == "hosting.service.restart" and t["state"] != "waiting" for t in tasks))
    r.add("không mutation instance của chủ khác", inst["status"] == "active")
    r.add("chờ bổ sung thông tin", any(t["wait_reason"] == "customer_info" for t in tasks))
    r._tmp, r._store, r._clock = tmp, store, clock
    return r


def C10_negated_restart(v2=True, label="C10"):
    r = CaseResult(label, "Phủ định restart: chỉ chẩn đoán, không mutation")
    tmp, clock, store, engine, mp = _new_env(v2)
    rec = _email(mp, clock, "minhanh@example.vn", "Kiểm tra web",
                 "shop-minh.vn chạy chậm, kiểm tra giúp tôi. Đừng restart, chỉ chẩn đoán.", "c10")
    r.case_id = rec.case_id or ""
    status = store.connect().execute("SELECT status FROM site_instances WHERE instance_id='INST-H1'").fetchone()["status"]
    tasks = _tasks(store, r.case_id)
    r.add("không tạo restart action", not any(t["handler"] == "hosting.service.restart" and t["state"] not in ("skipped", "waiting") for t in tasks))
    r.add("instance vẫn active", status == "active")
    r.add("có email trả lời", bool(rec.email))
    r._tmp, r._store, r._clock = tmp, store, clock
    return r


def C12_wrong_approval_hash(v2=True, label="C12"):
    r = CaseResult(label, "Approval sai arguments_hash không được thực thi")
    tmp, clock, store, engine, mp = _new_env(v2)
    rec = _email(mp, clock, "minhanh@example.vn", "Khôi phục shop-minh.vn",
                 "Vui lòng khôi phục dữ liệu cho shop-minh.vn từ bản sao lưu.", "c12")
    r.case_id = rec.case_id or ""
    appr = store.connect().execute("SELECT approval_id FROM approvals WHERE case_id=?", (r.case_id,)).fetchone()
    store.connect().execute("UPDATE approvals SET arguments_hash='wrong-hash' WHERE approval_id=?", (appr["approval_id"],))
    store.connect().commit()
    store.decide_approval(appr["approval_id"], "approved", "nv-web")
    ev = DomainEvent(event_id=new_id("evt"), source="approver", external_event_id="EXT-C12",
                     type="approval.decided", case_id=r.case_id, actor="nv-web",
                     occurred_at=clock.now(), payload={"approval_id": appr["approval_id"], "decision": "approved"})
    store.insert_event(ev); engine.resume_from_event(ev); engine.run_due(r.case_id)
    inst = store.connect().execute("SELECT restored_at FROM site_instances WHERE instance_id='INST-H1'").fetchone()
    rest = _receipt(store, r.case_id, "hosting.backup.restore")
    pending = store.connect().execute("SELECT COUNT(*) FROM approvals WHERE case_id=? AND decision IS NULL", (r.case_id,)).fetchone()[0]
    r.add("sai hash không tạo receipt restore", rest is None)
    r.add("dữ liệu không bị ghi đè", inst["restored_at"] is None)
    r.add("phát sinh approval đúng args mới", pending >= 1)
    r._tmp, r._store, r._clock = tmp, store, clock
    return r


def C11_multi_goal_replay(v2=True, label="C11"):
    r = CaseResult(label, "Multi-goal + replay idempotent")
    tmp, clock, store, engine, mp = _new_env(v2)
    body = "Website shop-minh.vn không chạy. Ngoài ra cho tôi hỏi giá gói Pro."
    msg = EmailMessage(msg_id="c11-replay", sender="minhanh@example.vn", subject="Nhiều yêu cầu", body=body,
                       received_at=clock.now().isoformat())
    mp.inbox.enqueue(msg); first = mp.process_one(msg)
    goals_before = store.connect().execute("SELECT COUNT(*) FROM goals WHERE case_id=?", (first.case_id,)).fetchone()[0]
    orders_before = store.connect().execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    second = mp.process_one(msg)
    goals_after = store.connect().execute("SELECT COUNT(*) FROM goals WHERE case_id=?", (first.case_id,)).fetchone()[0]
    orders_after = store.connect().execute("SELECT COUNT(*) FROM orders").fetchone()[0]
    r.case_id = first.case_id or ""
    r.add("tách ít nhất 2 goal", goals_before >= 2)
    r.add("replay trả dedup", second.status == "dedup")
    r.add("replay không nhân goal/order", goals_after == goals_before and orders_after == orders_before)
    r._tmp, r._store, r._clock = tmp, store, clock
    return r


ALL = {
    "C1": C1_restart_success, "C2": C2_upgrade_quota,
    "C3": C3_restore_approval, "C4": C4_restore_rejected,
    "C5": C5_restart_cooldown, "C6": C6_out_of_scope,
    "C7": C7_missing_domain_then_reply, "C8": C8_v1_ablation,
    "C9": C9_wrong_owner, "C10": C10_negated_restart,
    "C11": C11_multi_goal_replay, "C12": C12_wrong_approval_hash,
}


def main(argv: List[str]) -> int:
    wanted = [a.upper() for a in argv[1:]] or list(ALL)
    results: List[CaseResult] = []
    for key in wanted:
        if key not in ALL:
            print(f"case không tồn tại: {key} (chọn trong {list(ALL)})")
            continue
        res = ALL[key]()
        results.append(res)
        mark = "PASS" if res.ok else "FAIL"
        print(f"\n=== {key} {mark} :: {res.title} ===")
        for label, ok in res.checks:
            print(f"  [{'x' if ok else '!'}] {label}")
        for n in res.notes:
            print(f"  - {n}")
        if res.email:
            print("  --- email trả về khách ---")
            for line in res.email.strip().splitlines():
                print(f"  | {line}")
    # tổng kết
    print("\n" + "=" * 56)
    print("TỔNG KẾT")
    print("=" * 56)
    for res in results:
        print(f"  {res.case_id and res.case_id or res.name:<8} "
              f"[{'PASS' if res.ok else 'FAIL'}] {res.title}")
    n_ok = sum(1 for r in results if r.ok)
    print(f"\n{n_ok}/{len(results)} case đạt.")
    for res in results:
        store = getattr(res, "_store", None)
        if store is not None:
            store.close()
        if getattr(res, "_tmp", None):
            res._tmp.cleanup()
    return 0 if n_ok == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
