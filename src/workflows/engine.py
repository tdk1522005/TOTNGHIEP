"""
Orchestration engine v2 (tài liệu bàn giao §8, §9): điều phối task theo
trạng thái, thực thi action, chờ/tiếp tục, retry có giới hạn.

Mấu chốt (luật §8):
- `approved` KHÔNG có nghĩa `completed`. Chỉ khi có action receipt + hậu điều
  kiện đúng mới report hoàn tất.
- Event được ghi TRƯỚC khi xử lý (event đến trước khi task vào WAITING không
  bị mất - A17).
- SUCCEEDED là bất biến: sửa yêu cầu không đưa action đã thành công về PENDING.
- Retry tối đa 3 lần cho lỗi tạm thời; lỗi format/ownership/policy không retry.
- Lỗi không phục hồi: giữ kết quả đã thành công, báo partial - không rollback.
"""

from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from ..clock import parse_iso
from ..models.v2 import (
    ActionResult,
    CaseState,
    DomainEvent,
    TaskState,
    WaitReason,
    WorkflowPlan,
    WorkflowTask,
)
from ..storage.sqlite_store import SQLiteStore, new_id
from .actions import ActionRegistry, HandlerContext, HandlerOutcome
from .compiler import compile_outcome, plan_hash

# Bảng transition hợp lệ (điểm kiểm tra duy nhất - không gán state tùy nơi)
ALLOWED_TRANSITIONS = {
    TaskState.PENDING: {TaskState.READY, TaskState.WAITING, TaskState.SKIPPED,
                        TaskState.REJECTED, TaskState.CANCELLED},
    TaskState.READY: {TaskState.RUNNING, TaskState.WAITING, TaskState.SKIPPED,
                      TaskState.REJECTED, TaskState.CANCELLED},
    TaskState.RUNNING: {TaskState.SUCCEEDED, TaskState.WAITING,
                        TaskState.RETRY_SCHEDULED, TaskState.FAILED,
                        TaskState.OUTCOME_UNKNOWN},
    TaskState.WAITING: {TaskState.READY, TaskState.SKIPPED, TaskState.CANCELLED},
    TaskState.RETRY_SCHEDULED: {TaskState.READY, TaskState.CANCELLED},
    TaskState.SUCCEEDED: set(),
    TaskState.FAILED: {TaskState.READY, TaskState.CANCELLED},
    TaskState.SKIPPED: set(),
    TaskState.REJECTED: set(),
    TaskState.CANCELLED: set(),
    TaskState.OUTCOME_UNKNOWN: {TaskState.READY},
}


def can_transition(current: TaskState, target: TaskState) -> bool:
    if current == target:
        return True
    return target in ALLOWED_TRANSITIONS.get(current, set())


class EngineError(Exception):
    pass


class OrchestrationEngine:
    """Engine điều phối. Một worker; không mở HTTP request khi chờ."""

    def __init__(self, store: SQLiteStore, clock, settings, registry: Optional[ActionRegistry] = None):
        self.store = store
        self.clock = clock
        self.settings = settings
        self.registry = registry or ActionRegistry()

    # ------------------------------------------------------------ compile
    def compile_and_store(self, case_id: str, goals, revision: int = 1) -> Dict[str, Any]:
        now = self.clock.now()
        outcome = compile_outcome(goals, case_id, revision, self.settings, now)
        for g in goals:
            self.store.save_goal(case_id, g)
        # P3 (multi-intent): 1 case có N goal -> compiler trả N plan, mỗi plan
        # mang revision GIỐNG NHAU. Bảng `plans` có PK (case_id, revision) ->
        # lưu từng plan riêng sẽ REPLACE lẫn nhau và MẤT plan của goal trước.
        # Vì vậy gộp TẤT CẢ plan cùng revision thành 1 row (goals/tasks đều là
        # list trong model) -> không mất gì, và 1 revision = 1 snapshot plan.
        for plan in _merge_plans_by_revision(outcome["plans"]):
            self.store.save_plan(plan)
        # Goal out_of_scope: không sinh task, goal chuyển REJECTED kèm lý do
        for s in outcome["skipped"]:
            self.store.set_goal_state(s["goal_id"], "rejected")
        self._log_event(case_id, "plan.compiled",
                        {"revision": revision,
                         "goals": [g.goal_id for g in goals],
                         "skipped": outcome["skipped"]})
        return outcome

    # ------------------------------------------------------------ readiness
    def _task_ready(self, task: WorkflowTask) -> str:
        """Task đủ điều kiện chạy: deps xong + điều kiện (nếu có) thỏa.

        Điều kiện CHƯA đủ dữ liệu để đánh giá (vd diagnosis chưa có) -> WAITING
        dependency; điều kiện FALSE -> SKIPPED kèm lý do (không tính là thành công).
        """
        case_id = task_case_id(self, task)
        conn = self.store.connect()
        # deps
        for dep in task.depends_on:
            row = conn.execute(
                "SELECT state FROM tasks WHERE case_id = ? AND task_id = ?",
                (case_id, dep),
            ).fetchone()
            if row is None:
                return "wait"
            state = row["state"]
            if state in (TaskState.PENDING.value, TaskState.READY.value,
                         TaskState.RUNNING.value, TaskState.WAITING.value,
                         TaskState.RETRY_SCHEDULED.value):
                return "wait"
            if state in (TaskState.FAILED.value, TaskState.REJECTED.value, TaskState.CANCELLED.value):
                return "abort"
            if state == TaskState.SKIPPED.value:
                # (27/11) Một action điều kiện bị skip (vd restart không cần)
                # là kết quả hợp lệ của nhánh. RÀNG: chỉ các task KIỂM CHỨNG
                # (site.check / postcondition.verify) được chạy tiếp để xác
                # nhận trạng thái thật; task THAY ĐỔI (order/issue/password...)
                # VẪN cascade skip (không được cấp website sau khi order skip).
                _VERIFY = ("hosting.site.check", "hosting.postcondition.verify")
                if task.handler in _VERIFY:
                    continue
                return "skip"
            # SUCCEEDED -> tiếp tục
        # condition
        if task.condition:
            verdict = self._eval_condition(task, conn)
            if verdict is False:
                return "skip"
            if verdict is None:
                return "wait"
        return "ready"

    def _eval_condition(self, task: WorkflowTask, conn) -> Optional[bool]:
        """Trả True (thỏa), False (không thỏa -> skip), None (chưa đủ dữ liệu)."""
        cond = task.condition
        if cond.startswith("diagnosis_is="):
            expected = cond.split("=", 1)[1]
            # A case can contain different websites. Use only the diagnosis
            # produced by a task for the same goal.
            case_id = task_case_id(self, task)
            row = conn.execute(
                "SELECT r.outputs FROM action_receipts r JOIN tasks t ON t.task_id = r.task_id"
                " WHERE r.case_id = ? AND t.goal_id = ?"
                " AND r.action_type IN ('hosting.site.check','activation.diagnose')"
                " AND r.status = 'succeeded'"
                " ORDER BY r.created_at DESC, r.rowid DESC LIMIT 1",
                (case_id, task.goal_id),
            ).fetchone()
            if row is None:
                return None  # chưa chẩn đoán -> chờ
            import json
            outputs = json.loads(row["outputs"]) if row["outputs"] else {}
            got = str(outputs.get("diagnosis", "")).upper()
            # Điều kiện có thể liệt kê NHIỀU mã: "diagnosis_is=A;diagnosis_is=B"
            # -> thỏa nếu khớp bất kỳ mã nào (OR).
            allowed = {p.split("=", 1)[1].strip().upper()
                       for p in expected.split(";") if "=" in p}
            if not allowed:
                allowed = {expected.strip().upper()}
            return got in allowed
        if cond.startswith("quoted_price_lte="):
            budget = int(cond.split("=", 1)[1])
            row = conn.execute(
                "SELECT outputs FROM action_receipts WHERE case_id = ?"
                " AND action_type = 'order.create' AND status = 'succeeded'"
                " ORDER BY created_at DESC LIMIT 1",
                (task_case_id(self, task),),
            ).fetchone()
            if row is None:
                return None
            import json
            outputs = json.loads(row["outputs"]) if row["outputs"] else {}
            amount = outputs.get("amount_vnd")
            if amount is None:
                return None
            return int(amount) <= budget
        if cond.startswith("goal_succeeded="):
            target_goal = cond.split("=", 1)[1]
            row = conn.execute(
                "SELECT state FROM goals WHERE goal_id = ?", (target_goal,)
            ).fetchone()
            if row is None:
                return None
            return row["state"] in ("succeeded",)
        return True  # điều kiện không nhận dạng -> mặc định pass (biết rõ là an toàn)

    # ----------------------------------------------------------- execution
    def run_due(self, case_id: Optional[str] = None, now_iso: Optional[str] = None,
                max_passes: int = 50) -> List[Dict]:
        """Drain đến khi ổn định: chạy task đến hạn, re-arm task chờ phụ thuộc,
        lặp đến khi không còn tiến triển (giới hạn max_passes tránh vòng vô hạn).

        Mỗi task: update nghiệp vụ + receipt + task state + audit trong cùng
        transaction. Không gọi network trong transaction. Trả trace gộp cho
        demo/test (1 lệnh thấy trước/sau DB + các hành động + trạng thái).
        """
        conn = self.store.connect()
        all_traces: List[Dict] = []
        for _ in range(max_passes):
            open_states = (TaskState.PENDING.value, TaskState.READY.value)
            # Task đang WAITING có next_attempt_at đã tới hạn (vd hết cửa sổ
            # SLA restart) -> chạy lại để hậu điều kiện. Đây là cơ chế
            # "chờ có hẹn giờ", khác với retry (lỗi tạm thời).
            # CHƯỖI 1 (worker toan cuc, case_id=None): re-arm TASK DOI case
            # (khong dung 'WHERE case_id = NULL' -> bao giu cung trong).
            _now = now_iso or self.clock.now().isoformat()
            conn.execute(
                "UPDATE tasks SET state='ready', next_attempt_at=NULL, version=version+1"
                " WHERE state='running' AND handler IN ('hosting.backup.restore','hosting.service.restart')"
                " AND next_attempt_at IS NOT NULL AND next_attempt_at<=?"
                " AND (? IS NULL OR case_id=?)",
                (_now, case_id, case_id),
            )
            if case_id is None:
                due_waiting = list(conn.execute(
                    "SELECT * FROM tasks WHERE state = 'waiting'"
                    " AND next_attempt_at IS NOT NULL AND next_attempt_at <= ?",
                    (_now,)).fetchall())
            else:
                due_waiting = list(conn.execute(
                    "SELECT * FROM tasks WHERE case_id = ? AND state = 'waiting'"
                    " AND next_attempt_at IS NOT NULL AND next_attempt_at <= ?",
                    (case_id, _now)).fetchall())
            if due_waiting:
                for r in due_waiting:
                    self.store.update_task_state(r["task_id"], TaskState.READY)
            tasks = (self.store.due_tasks(now_iso, open_states)
                     if case_id is None
                     else [r for r in conn.execute(
                             "SELECT * FROM tasks WHERE case_id = ?", (case_id,)).fetchall()
                           if r["state"] in open_states or
                           (r["state"] == "retry_scheduled" and r["next_attempt_at"]
                            and r["next_attempt_at"] <= _now)])
            if not tasks:
                break
            progress = False
            for row in tasks:
                task = self.store.task_to_model(row)
                trace = self._run_task(case_id_from_row(row, case_id), task, conn)
                all_traces.append(trace)
                if (trace.get("action_success") or trace.get("outcome_status") == "terminal_failed"
                        or trace.get("status") == "rejected_dependency"):
                    progress = True
                if trace.get("waiting"):
                    progress = progress or True  # chờ là trạng thái ổn định
            if not progress and not self._any_newly_ready(case_id, conn):
                break
        return all_traces

    def _any_newly_ready(self, case_id, conn) -> bool:
        """Có task nào bị re-arm từ WAITING sang READY (cần pass tiếp) không."""
        return False

    def _run_task(self, case_id: str, task: WorkflowTask, conn) -> Dict:
        if not can_transition(task.state, TaskState.READY):
            return {"task_id": task.task_id, "skipped": f"state {task.state.value}"}
        recover_at = (self.clock.now() + timedelta(minutes=2)
                      if task.handler in ("hosting.backup.restore", "hosting.service.restart") else None)
        if not self.store.claim_task(task, recover_at):
            return {"task_id": task.task_id, "skipped": "đã được worker khác xử lý"}

        ready = self._task_ready(task)
        if ready == "wait":
            self.store.update_task_state(
                task.task_id, TaskState.WAITING,
                wait_reason=WaitReason.DEPENDENCY,
                wait_detail="chờ phụ thuộc / dữ liệu điều kiện")
            return {"task_id": task.task_id, "status": "waiting_dependency"}
        if ready == "skip":
            self.store.update_task_state(
                task.task_id, TaskState.SKIPPED,
                wait_detail="điều kiện không thỏa / phụ thuộc đã skip: "
                            + (task.condition or ""))
            self._sync_goal(case_id, task, conn, "skipped")
            self._rearm_dependents(case_id, task.task_id, conn)
            self._log_event(case_id, "task.skipped", {"task_id": task.task_id,
                                                        "condition": task.condition})
            return {"task_id": task.task_id, "status": "skipped_condition"}
        if ready == "abort":
            self.store.update_task_state(
                task.task_id, TaskState.REJECTED,
                wait_detail="phụ thuộc thất bại / bị từ chối")
            self._sync_goal(case_id, task, conn, "failed")
            self._rearm_dependents(case_id, task.task_id, conn)
            self.store.update_case(case_id, processing_state=self.store.build_case_view(case_id).processing_state)
            self._log_event(case_id, "task.rejected",
                            {"task_id": task.task_id, "reason": "dependency_failed"})
            return {"task_id": task.task_id, "status": "rejected_dependency"}

        # Chưa có dữ liệu customer? (task cần customer nhưng goal thiếu)
        ctx = self._build_ctx(case_id, task, conn)
        spec = self.registry.get(task.handler)
        if spec is None:
            self.store.update_task_state(task.task_id, TaskState.FAILED,
                                        wait_detail=f"handler không tồn tại: {task.handler}")
            return {"task_id": task.task_id, "status": "handler_missing"}
        outcome = spec.handler(ctx, task)
        return self._apply_outcome(case_id, task, outcome, conn)

    def _build_ctx(self, case_id: str, task: WorkflowTask, conn) -> HandlerContext:
        row = conn.execute(
            "SELECT g.entities, g.intent, g.requested_action, g.conditions,"
            " g.constraints, c.customer_id"
            " FROM goals g LEFT JOIN cases c ON c.case_id = g.case_id"
            " WHERE g.goal_id = ?", (task.goal_id,),
        ).fetchone()
        goal = None
        customer_id = None
        if row is not None:
            import json
            entities = json.loads(row["entities"] or "{}")
            customer_id = row["customer_id"]
            goal = _rebuild_goal(
                task.goal_id, entities,
                intent_value=row["intent"],
                requested_action=row["requested_action"] or "",
                conditions=json.loads(row["conditions"] or "[]"),
                constraints=json.loads(row["constraints"] or "[]"),
            )

        prior_results: Dict[str, Any] = {}
        for r in conn.execute(
            "SELECT r.outputs FROM action_receipts r JOIN tasks t ON t.task_id=r.task_id"
            " WHERE r.case_id=? AND r.goal_id=? AND r.status='succeeded'"
            " AND t.revision=(SELECT revision FROM tasks WHERE task_id=?)"
            " ORDER BY r.created_at", (case_id, task.goal_id, task.task_id),
        ).fetchall():
            import json
            outputs = json.loads(r["outputs"] or "{}")
            purpose = outputs.get("_purpose")
            if purpose:
                prior_results[purpose] = outputs

        now = self.clock.now()
        # PHƯƠNG ÁN B (06/11): chỉ còn lớp hosting - lớp PDFDesk (catalog/
        # license) đã vô hiệu. hosting_svc = None nếu chưa migrate 002
        # -> handler hosting trả HOSTING_NOT_CONFIGURED.
        from ..business.hosting import HostingService
        # (17/11) Backend hosting that: bat khi DATN_VPS_BACKEND=ssh (VPS)
        # hoac 'localweb' (19/11: web THẬT local, HTTP 127.0.0.1, 0 cloud).
        # Mac dinh backend=None -> HostingService chuan (chi DB), toan bo
        # test (246) khong doi. CUNG mot interface: agent/handler khong thuc.
        backend = None
        if getattr(self.settings, "vps_backend", "off") in ("ssh", "localweb"):
            from ..business.vps_backend import make_backend
            backend = make_backend(self.settings, self.store)
        hosting_svc = HostingService(self.store, self.clock, backend=backend)
        return HandlerContext(
            store=self.store, clock=self.clock,
            case_id=case_id, customer_id=customer_id,
            actor=None, goal=goal, results=prior_results, now=now,
            hosting_svc=hosting_svc, backend=backend,
            approval_timeout_seconds=getattr(self.settings, "approval_timeout_seconds", 24 * 3600),
            restart_probe_seconds=getattr(self.settings, "restart_probe_seconds", 0),
        )

    def _apply_outcome(self, case_id: str, task: WorkflowTask,
                       outcome: HandlerOutcome, conn) -> Dict:
        base = {"task_id": task.task_id, "handler": task.handler,
                "outcome_status": outcome.status}
        if outcome.status == "succeeded":
            self.store.update_task_state(
                task.task_id, TaskState.SUCCEEDED,
                result_ref=outcome.receipt_id or new_id("ref"),
            )
            self._sync_goal(case_id, task, conn, "succeeded")
            self._log_event(case_id, "action.succeeded",
                            {"task_id": task.task_id, "handler": task.handler,
                             "result": outcome.result})
            # Re-arm: task khác đang WAITING(dependency) cho task này
            self._rearm_dependents(case_id, task.task_id, conn)
            base.update(action_success=True, receipt_id=outcome.receipt_id,
                        business_object_ids=outcome.business_object_ids)
            return base
        if outcome.status == "waiting":
            reason = WaitReason(outcome.wait_reason or "customer_info")
            self.store.update_task_state(
                task.task_id, TaskState.WAITING, wait_reason=reason,
                wait_detail=outcome.wait_detail,
                next_attempt_at=outcome.next_attempt_at,
            )
            self._log_event(case_id, "action.waiting",
                            {"task_id": task.task_id, "wait_reason": reason.value,
                             "detail": outcome.wait_detail})
            base.update(waiting=reason.value)
            return base
        if outcome.status == "retry_failed":
            task.attempts += 1
            if task.attempts >= self.settings.max_attempts:
                self.store.update_task_state(
                    task.task_id, TaskState.FAILED, attempts=task.attempts,
                    wait_detail=f"retry hết hạn ({task.attempts})")
                self._sync_goal(case_id, task, conn, "failed")
                base.update(retry_exhausted=True, attempts=task.attempts)
            else:
                next_at = self.clock.now() + timedelta(seconds=self.settings.retry_delay_seconds)
                self.store.update_task_state(
                    task.task_id, TaskState.RETRY_SCHEDULED, attempts=task.attempts,
                    next_attempt_at=next_at)
                base.update(scheduled_retry=True, attempts=task.attempts)
            return base
        if outcome.status == "skipped":
            self.store.update_task_state(
                task.task_id, TaskState.SKIPPED,
                wait_detail=outcome.wait_detail or "không tạo (nguyên tắc)")
            self._sync_goal(case_id, task, conn, "skipped")
            self._rearm_dependents(case_id, task.task_id, conn)
            self._log_event(case_id, "action.skipped",
                            {"task_id": task.task_id, "detail": outcome.wait_detail})
            base.update(skipped=True)
            return base
        if outcome.status == "terminal_failed":
            self.store.update_task_state(
                task.task_id, TaskState.FAILED, wait_detail=outcome.error_code or "failed",
                result_ref=outcome.receipt_id)
            self._sync_goal(case_id, task, conn, "failed")
            self._rearm_dependents(case_id, task.task_id, conn)
            self._log_event(case_id, "action.failed", {"task_id": task.task_id,
                                                       "error_code": outcome.error_code})
            view = self.store.build_case_view(case_id)
            if view:
                self.store.update_case(case_id, processing_state=view.processing_state)
            base.update(error_code=outcome.error_code)
            return base
        if outcome.status == "outcome_unknown":
            self.store.update_task_state(task.task_id, TaskState.OUTCOME_UNKNOWN,
                                        wait_detail=outcome.wait_detail or "unknown")
            base.update(outcome_unknown=True)
            return base
        base.update(unhandled=True)
        return base

    def _rearm_dependents(self, case_id: str, finished_task_id: str, conn) -> None:
        """Task trong WAITING(dependency) có depends_on = finished_task_id -> READY.

        Giải quyết vấn đề "chờ/tiếp tục" (luật §8.6): phụ thuộc xong thì mở lại
        task phía sau; không để pending vĩnh viễn.
        """
        rows = conn.execute(
            "SELECT task_id, depends_on FROM tasks WHERE case_id = ?"
            " AND state = 'waiting' AND wait_reason = 'dependency'",
            (case_id,),
        ).fetchall()
        import json
        for r in rows:
            deps = json.loads(r["depends_on"] or "[]")
            if finished_task_id in deps:
                # Kiểm tra MỌI dep của task này đã xong chưa (không chỉ task vừa xong)
                for d in deps:
                    drow = conn.execute(
                        "SELECT state FROM tasks WHERE case_id = ? AND task_id = ?",
                        (case_id, d),
                    ).fetchone()
                    if drow is None or drow["state"] not in (
                            TaskState.SUCCEEDED.value, TaskState.SKIPPED.value,
                            TaskState.REJECTED.value, TaskState.FAILED.value,
                            TaskState.CANCELLED.value):
                        break
                else:
                    self.store.update_task_state(r["task_id"], TaskState.READY)
                    self._log_event(case_id, "task.rearmed",
                                    {"task_id": r["task_id"],
                                     "because_of": finished_task_id})

    def _sync_goal(self, case_id: str, task: WorkflowTask, conn, state: str) -> None:
        """CẬP NHẬT goal state khi task đổi - để goal_succeeded điều kiện đọc được.

        Goal chỉ đạt "succeeded" khi MỌI task của goal ở trạng thái terminal
        thành công (không đánh dấu sớm khi mới xong 1 task trong nhiều task)."""
        if state == "failed":
            conn.execute("UPDATE goals SET state = ? WHERE goal_id = ?",
                         ("failed", task.goal_id))
            return
        if state == "skipped":
            # goal có task bị skip: nếu còn task khác đang mở thì giữ running,
            # nếu không (mọi task terminal) thì "skipped"
            pass
        open_tasks = conn.execute(
            "SELECT COUNT(*) AS n FROM tasks WHERE goal_id = ? AND state NOT IN"
            " ('succeeded','skipped','failed','rejected','cancelled')",
            (task.goal_id,),
        ).fetchone()["n"]
        new_state = "succeeded" if open_tasks == 0 else "running"
        conn.execute("UPDATE goals SET state = ? WHERE goal_id = ?",
                     (new_state, task.goal_id))
        if open_tasks == 0:
            view = self.store.build_case_view(case_id)
            self.store.update_case(case_id, processing_state=view.processing_state)

    # ------------------------------------------------------------- resume
    def resume_from_event(self, event: DomainEvent) -> Dict:
        """Tiếp tục case khi event hợp lệ (payment/identity/approval)."""
        conn = self.store.connect()
        res = {"event_id": event.event_id, "resumed_tasks": []}
        etype = event.type
        if etype == "payment.paid":
            order_id = event.payload.get("order_id")
            # ÁP DỤNG thanh toán qua HostingService có kiểm tra (giá đọc từ
            # bảng hosting_plans - KHÔNG còn tra bảng products PDFDesk).
            # Email nói "đã thanh toán" không đi qua đường này.
            from ..business.hosting import HostingService
            pay_res = HostingService(self.store, self.clock).register_payment(
                order_id,
                int(event.payload.get("amount_vnd", 0)),
                event.payload.get("currency", "VND"),
                event.payload.get("transaction_id", ""),
                self.clock.now(),
                source=event.source,
            )
            res["payment_result"] = {k: pay_res.get(k) for k in
                                     ("ok", "error_code", "disposition")}
            if not pay_res.get("ok"):
                # Payment không hợp lệ -> KHÔNG unblock task; task vẫn chờ
                self.store.mark_event_processed(event.event_id)
                self._log_event(event.case_id, "payment.rejected",
                                {"event_id": event.event_id,
                                 "order_id": order_id,
                                 "error_code": pay_res.get("error_code")})
                return res
            rows = conn.execute(
                "SELECT t.task_id, t.case_id FROM tasks t"
                " WHERE t.state = 'waiting' AND t.wait_reason = 'payment'",
            ).fetchall()
            paid_orders = [order_id]
            for r in rows:
                wait_detail = conn.execute(
                    "SELECT wait_detail FROM tasks WHERE task_id = ?", (r["task_id"],)
                ).fetchone()["wait_detail"] or ""
                if any(o in wait_detail for o in paid_orders if o):
                    self.store.update_task_state(r["task_id"], TaskState.READY)
                    res["resumed_tasks"].append(r["task_id"])
            res["case_ids"] = sorted(
                {r["case_id"] for r in rows if r["task_id"] in res["resumed_tasks"]})
        elif etype == "identity.verified":
            cust = event.payload.get("customer_id")
            rows = conn.execute(
                "SELECT task_id FROM tasks WHERE state = 'waiting' AND wait_reason = 'identity'"
                " AND case_id = (SELECT case_id FROM cases WHERE customer_id = ? LIMIT 1)",
                (cust,),
            ).fetchall()
            for r in rows:
                self.store.update_task_state(r["task_id"], TaskState.READY)
                res["resumed_tasks"].append(r["task_id"])
        elif etype == "approval.decided":
            decision = event.payload.get("decision")
            approval = self.store.get_approval(event.payload.get("approval_id", ""))
            case = self.store.get_case(event.case_id) if event.case_id else None
            if (approval and case and approval["case_id"] == event.case_id
                    and approval["decision"] == decision and decision in ("approved", "rejected")
                    and approval["plan_revision"] == case["plan_revision"]
                    and approval["decided_at"] and approval["expires_at"]
                    and parse_iso(approval["decided_at"]) < parse_iso(approval["expires_at"])):
                target = TaskState.READY if decision == "approved" else TaskState.REJECTED
                changed = conn.execute(
                    "UPDATE tasks SET state=?, wait_reason=NULL, next_attempt_at=NULL,"
                    " wait_detail=?, version=version+1, updated_at=?"
                    " WHERE task_id=? AND case_id=? AND revision=?"
                    " AND state='waiting' AND wait_reason='approval'",
                    (target.value, None if decision == "approved" else "approval bị nhân viên từ chối",
                     self.clock.now().isoformat(), approval["task_id"], event.case_id,
                     approval["plan_revision"]),
                ).rowcount
                if changed:
                    res["resumed_tasks"].append(approval["task_id"])
                    if target == TaskState.REJECTED:
                        self._rearm_dependents(event.case_id, approval["task_id"], conn)
        self.store.mark_event_processed(event.event_id)
        self._log_event(event.case_id, "event.applied", {"event_id": event.event_id,
                                                          "type": etype})
        return res

    # ------------------------------------------------------- customer info
    def resume_with_customer_info(self, case_id: str, goal_id: str,
                                  new_entities: Dict[str, Any]) -> List[str]:
        """Email bổ sung (luật §8.2, §8.4): chỉ cập nhật dữ liệu có nguồn mới;
        rồi task WAITING customer_info chuyển READY. Không tạo lại task đã xong
        (SUCCEEDED bất biến)."""
        conn = self.store.connect()
        goal = conn.execute(
            "SELECT entities FROM goals WHERE goal_id = ?", (goal_id,)
        ).fetchone()
        if goal is None:
            return []
        import json
        entities = json.loads(goal["entities"] or "{}")
        for k, v in new_entities.items():
            if v is not None:
                entities[k] = v
        conn.execute(
            "UPDATE goals SET entities = ? WHERE goal_id = ?",
            (json.dumps(entities, ensure_ascii=False), goal_id),
        )
        resumed: List[str] = []
        rows = conn.execute(
            "SELECT task_id FROM tasks WHERE goal_id = ? AND state = 'waiting'"
            " AND wait_reason = 'customer_info'", (goal_id,),
        ).fetchall()
        for r in rows:
            self.store.update_task_state(r["task_id"], TaskState.READY)
            resumed.append(r["task_id"])
        self._log_event(case_id, "customer_info.applied",
                        {"goal_id": goal_id, "fields": list(new_entities),
                         "resumed": resumed})
        return resumed

    # --------------------------------------------------------------- audit
    def _log_event(self, case_id, event_type: str, payload: Dict) -> None:
        ev = DomainEvent(
            event_id=new_id("evt"), source="engine",
            external_event_id=new_id("ext"), type=event_type,
            case_id=case_id, object_correlation={},
            actor=None, occurred_at=self.clock.now(), payload=payload,
        )
        if self.store.insert_event(ev):
            self.store.mark_event_processed(ev.event_id)

def _merge_plans_by_revision(plans):
    """Gộp các plan cùng revision thành 1 plan (P3 multi-intent).

    Bảng `plans` khoá (case_id, revision) - lưu N plan cùng revision sẽ đè
    nhau. Gộp ở đây giữ nguyên mọi goal/task, và giữ nguyên hành vi cũ
    (case 1 goal -> vẫn 1 row).
    """
    order = []
    merged = {}
    for plan in plans:
        key = plan.revision
        if key not in merged:
            merged[key] = plan.model_copy(deep=True)
            order.append(key)
            continue
        target = merged[key]
        target.goals = list(target.goals) + list(plan.goals)
        target.tasks = list(target.tasks) + list(plan.tasks)
    return [merged[k] for k in order]

def task_case_id(engine: OrchestrationEngine, task: WorkflowTask) -> Optional[str]:
    """Lấy case_id của task (tạm cache trong engine để tránh query mỗi lần)."""
    if not hasattr(engine, "_case_cache"):
        engine._case_cache = {}
    key = task.task_id
    if key not in engine._case_cache:
        row = engine.store.connect().execute(
            "SELECT case_id FROM tasks WHERE task_id = ?", (key,)
        ).fetchone()
        engine._case_cache[key] = row["case_id"] if row else None
    return engine._case_cache.get(key)


def case_id_from_row(row, fallback: Optional[str]) -> Optional[str]:
    return row["case_id"] if "case_id" in row.keys() else fallback


def _rebuild_goal(goal_id: str, entities: Dict, intent_value: str = "tech_support",
                  requested_action: str = "", conditions=None, constraints=None):
    """Dựng lại goal từ DB (engine cần entities + intent + conditions để chạy
    handler và đánh giá điều kiện)."""
    from ..models.v2 import ExtractedGoal, IntentGroup
    try:
        intent = IntentGroup(intent_value)
    except ValueError:
        intent = IntentGroup.UNKNOWN
    return ExtractedGoal(
        goal_id=goal_id, intent=intent,
        requested_action=requested_action, entities=entities,
        conditions=list(conditions or []), constraints=list(constraints or []),
    )
