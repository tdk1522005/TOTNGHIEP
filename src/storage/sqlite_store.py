"""
SQLite store (tài liệu bàn giao §7): connection / transaction / migration / repository.

Ranh giới trách nhiệm: file này KHÔNG chứa logic LLM. Chỉ lưu trữ và truy vấn.

Quy tắc quan trọng:
- Migration có phiên bản, không xóa DB cũ khi app khởi động.
- Mutate nghiệp vụ + receipt + task state + audit event trong CÙNG transaction.
- Không gọi network trong transaction SQLite.
- Test dùng DB tạm, không dùng file demo/runtime đang chạy.
"""

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from ..clock import parse_iso
from ..models.v2 import (
    ActionResult,
    ActionStatus,
    Approval,
    CaseState,
    CaseView,
    DeliveryState,
    DomainEvent,
    GoalOutcome,
    TaskState,
    WaitReason,
    WorkflowPlan,
    WorkflowTask,
)

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json_loads(value: Optional[str], default: Any) -> Any:
    if not value:
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def new_id(prefix: str) -> str:
    """Sinh id có prefix để dễ đọc log/trace."""
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


class SQLiteStore:
    """Repository mỏng trên sqlite3 stdlib."""

    def __init__(self, db_path: Path | str, clock=None):
        self.db_path = Path(db_path)
        self.clock = clock
        self._conn: Optional[sqlite3.Connection] = None
        # Sợi chỉ: FastAPI/worker đa thread dùng chung 1 connection SQLite
        self._lock = threading.RLock()

    # ------------------------------------------------------------- lifecycle
    def connect(self) -> sqlite3.Connection:
        """Connection dùng chung, an toàn đa thread.

        check_same_thread=False + RLock: API (thread của FastAPI) và worker
        có thể dùng cùng store. WAL cho phép đọc không bị ghi chặn.
        """
        with self._lock:
            if self._conn is None:
                self.db_path.parent.mkdir(parents=True, exist_ok=True)
                conn = sqlite3.connect(str(self.db_path), isolation_level=None,
                                       check_same_thread=False, cached_statements=0)
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA foreign_keys = ON")
                # WAL: đọc không bị chặn bởi ghi; an toàn cho worker + API
                conn.execute("PRAGMA journal_mode = WAL")
                self._conn = conn
                self.migrate()
        return self._conn

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    def migrate(self) -> int:
        """Áp dụng migration chưa chạy. KHÔNG xóa dữ liệu cũ."""
        conn = self.connect()
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            " version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL,"
            " description TEXT)"
        )
        applied = {
            row[0]
            for row in conn.execute("SELECT version FROM schema_migrations")
        }
        current = 0
        for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
            try:
                version = int(path.name.split("_")[0])
            except (ValueError, IndexError):
                continue
            if version in applied:
                continue
            sql = path.read_text(encoding="utf-8")
            conn.executescript(sql)
            conn.execute(
                "INSERT OR REPLACE INTO schema_migrations (version, applied_at, description)"
                " VALUES (?, ?, ?)",
                (version, _now_iso(), path.name),
            )
            current = version
        return current

    @contextmanager
    def transaction(self):
        """Transaction: commit khi thoát bình thường, rollback khi exception."""
        with self._lock:
            conn = self.connect()
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except Exception:
                conn.execute("ROLLBACK")
                raise
            else:
                conn.execute("COMMIT")

    # -------------------------------------------------------------- messages
    def insert_message(self, msg) -> bool:
        """Ghi message. Trả False nếu đã tồn tại (chống trùng email)."""
        conn = self.connect()
        try:
            conn.execute(
                "INSERT INTO messages (message_id, provider, external_message_id,"
                " external_thread_id, in_reply_to, sender, recipients, subject,"
                " raw_body, normalized_body, received_at, content_hash, created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    msg.message_id, msg.provider, msg.external_message_id,
                    msg.external_thread_id, msg.in_reply_to, msg.sender,
                    json.dumps(msg.recipients, ensure_ascii=False), msg.subject,
                    msg.raw_body, msg.normalized_body,
                    msg.received_at.isoformat() if hasattr(msg.received_at, "isoformat") else str(msg.received_at),
                    msg.content_hash, _now_iso(),
                ),
            )
            return True
        except sqlite3.IntegrityError:
            return False

    def get_message(self, message_id: str) -> Optional[sqlite3.Row]:
        row = self.connect().execute(
            "SELECT * FROM messages WHERE message_id = ?", (message_id,)
        ).fetchone()
        return row

    def find_message_by_external(self, provider: str, sender: str, external_message_id: str):
        return self.connect().execute(
            "SELECT * FROM messages WHERE provider = ? AND sender = ? AND external_message_id = ?",
            (provider, sender, external_message_id),
        ).fetchone()

    # ---------------------------------------------------------------- cases
    def create_case(self, case_id: str, sender: str, customer_id: Optional[str] = None,
                    processing_state: CaseState = CaseState.PROCESSING,
                    metadata: Optional[dict] = None) -> str:
        conn = self.connect()
        now = _now_iso()
        conn.execute(
            "INSERT OR IGNORE INTO cases (case_id, processing_state, sender, customer_id,"
            " plan_revision, delivery_state, created_at, updated_at, metadata)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (case_id, processing_state.value, sender, customer_id, 0,
             DeliveryState.PENDING.value, now, now,
             json.dumps(metadata or {}, ensure_ascii=False)),
        )
        return case_id

    def get_case(self, case_id: str) -> Optional[sqlite3.Row]:
        return self.connect().execute(
            "SELECT * FROM cases WHERE case_id = ?", (case_id,)
        ).fetchone()

    def update_case(self, case_id: str, **fields) -> None:
        if not fields:
            return
        if "processing_state" in fields and hasattr(fields["processing_state"], "value"):
            fields["processing_state"] = fields["processing_state"].value
        if "delivery_state" in fields and hasattr(fields["delivery_state"], "value"):
            fields["delivery_state"] = fields["delivery_state"].value
        fields["updated_at"] = _now_iso()
        cols = ", ".join(f"{k} = ?" for k in fields)
        self.connect().execute(
            f"UPDATE cases SET {cols} WHERE case_id = ?",
            (*fields.values(), case_id),
        )

    def link_case_message(self, case_id: str, message_id: str) -> None:
        self.connect().execute(
            "INSERT OR IGNORE INTO case_messages (case_id, message_id) VALUES (?,?)",
            (case_id, message_id),
        )

    # ---------------------------------------------------------------- goals
    def save_goal(self, case_id: str, goal) -> None:
        self.connect().execute(
            "INSERT OR REPLACE INTO goals (goal_id, case_id, intent, requested_action,"
            " entities, source_spans, conditions, constraints, uncertainties, state, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                goal.goal_id, case_id, goal.intent.value, goal.requested_action,
                json.dumps(goal.entities, ensure_ascii=False),
                json.dumps([s.model_dump(mode="json") for s in goal.source_spans], ensure_ascii=False),
                json.dumps(goal.conditions, ensure_ascii=False),
                json.dumps(goal.constraints, ensure_ascii=False),
                json.dumps(goal.uncertainties, ensure_ascii=False),
                "pending", _now_iso(),
            ),
        )

    def get_goals(self, case_id: str) -> List[sqlite3.Row]:
        return list(self.connect().execute(
            "SELECT * FROM goals WHERE case_id = ? ORDER BY created_at, goal_id", (case_id,)
        ))

    def set_goal_state(self, goal_id: str, state: str) -> None:
        self.connect().execute(
            "UPDATE goals SET state = ? WHERE goal_id = ?", (state, goal_id)
        )

    # ---------------------------------------------------------------- tasks
    def save_plan(self, plan: WorkflowPlan) -> None:
        """Lưu plan + tasks. Dùng khi revision tăng (yêu cầu đổi -> revision mới)."""
        conn = self.connect()
        conn.execute(
            "INSERT OR REPLACE INTO plans (case_id, revision, goals, tasks,"
            " template_version, policy_version, kb_snapshot, created_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (
                plan.case_id, plan.revision,
                json.dumps([g.model_dump(mode="json") for g in plan.goals], ensure_ascii=False),
                json.dumps([t.model_dump(mode="json") for t in plan.tasks], ensure_ascii=False),
                plan.template_version, plan.policy_version, plan.kb_snapshot,
                plan.created_at.isoformat() if plan.created_at else _now_iso(),
            ),
        )
        for task in plan.tasks:
            self._upsert_task(task, plan.case_id)
        conn.execute("UPDATE cases SET plan_revision=? WHERE case_id=? AND plan_revision<?",
                     (plan.revision, plan.case_id, plan.revision))

    def _upsert_task(self, task: WorkflowTask, case_id: str) -> None:
        self.connect().execute(
            "INSERT INTO tasks (task_id, case_id, goal_id, revision, handler, arguments,"
            " depends_on, condition, state, wait_reason, wait_detail, attempts,"
            " next_attempt_at, result_ref, version, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)"
            " ON CONFLICT(task_id) DO UPDATE SET state=excluded.state,"
            " wait_reason=excluded.wait_reason, wait_detail=excluded.wait_detail,"
            " attempts=excluded.attempts, next_attempt_at=excluded.next_attempt_at,"
            " result_ref=excluded.result_ref, version=excluded.version,"
            " updated_at=excluded.updated_at",
            (
                task.task_id, case_id, task.goal_id, 1, task.handler,
                json.dumps(task.arguments, ensure_ascii=False),
                json.dumps(task.depends_on, ensure_ascii=False), task.condition,
                task.state.value,
                task.wait_reason.value if task.wait_reason else None,
                task.wait_detail, task.attempts,
                task.next_attempt_at.isoformat() if task.next_attempt_at else None,
                task.result_ref, task.version, _now_iso(), _now_iso(),
            ),
        )

    def update_task_state(self, task_id: str, state: TaskState,
                         wait_reason: Optional[WaitReason] = None,
                         wait_detail: Optional[str] = None,
                         attempts: Optional[int] = None,
                         next_attempt_at: Optional[datetime] = None,
                         result_ref: Optional[str] = None) -> None:
        """Chuyển trạng thái task. KHÔNG đụng vào SUCCEEDED (bất biến)."""
        row = self.get_task(task_id)
        if row is None:
            raise KeyError(f"task không tồn tại: {task_id}")
        if row["state"] == TaskState.SUCCEEDED.value and state != TaskState.SUCCEEDED:
            raise ValueError(
                f"task {task_id} đã SUCCEEDED, không thể chuyển về {state.value}"
            )
        self.connect().execute(
            "UPDATE tasks SET state = ?, wait_reason = ?, wait_detail = ?,"
            " attempts = COALESCE(?, attempts), next_attempt_at = ?, result_ref = ?,"
            " version = version + 1, updated_at = ? WHERE task_id = ?",
            (
                state.value,
                wait_reason.value if wait_reason else None,
                wait_detail,
                attempts,
                next_attempt_at.isoformat() if next_attempt_at else None,
                result_ref,
                _now_iso(), task_id,
            ),
        )

    def get_task(self, task_id: str) -> Optional[sqlite3.Row]:
        return self.connect().execute(
            "SELECT * FROM tasks WHERE task_id = ?", (task_id,)
        ).fetchone()

    def claim_task(self, task: WorkflowTask, recover_at: Optional[datetime] = None) -> bool:
        """Only the worker that observes the current task version may start it."""
        return bool(self.connect().execute(
            "UPDATE tasks SET state='running', wait_reason=NULL, wait_detail=NULL,"
            " next_attempt_at=?, result_ref=NULL, version=version+1, updated_at=?"
            " WHERE task_id=? AND state=? AND version=?",
            (recover_at.isoformat() if recover_at else None, _now_iso(),
             task.task_id, task.state.value, task.version),
        ).rowcount)

    def get_tasks(self, case_id: str) -> List[sqlite3.Row]:
        return list(self.connect().execute(
            "SELECT * FROM tasks WHERE case_id = ? ORDER BY created_at, task_id", (case_id,)
        ))

    def due_tasks(self, now_iso: Optional[str] = None,
                  open_states: Optional[tuple] = None) -> List[sqlite3.Row]:
        """Task đến hạn chạy. Mặc định: PENDING/READY (chưa chạy),
        RETRY_SCHEDULED đã tới hạn."""
        if open_states is None:
            open_states = ("pending", "ready")
        now_iso = now_iso or _now_iso()
        placeholders = ",".join("?" for _ in open_states)
        return list(self.connect().execute(
            f"SELECT * FROM tasks WHERE state IN ({placeholders})"
            " OR (state = 'retry_scheduled'"
            " AND (next_attempt_at IS NULL OR next_attempt_at <= ?))"
            " ORDER BY created_at, task_id",
            (*open_states, now_iso),
        ))

    # --------------------------------------------------------------- events
    def insert_event(self, event: DomainEvent) -> bool:
        """Ghi event TRƯỚC khi xử lý. Trả False nếu event lặp."""
        conn = self.connect()
        try:
            conn.execute(
                "INSERT INTO events (event_id, source, external_event_id, type, case_id,"
                " object_correlation, actor, occurred_at, payload, processed_at, created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (
                    event.event_id, event.source, event.external_event_id, event.type,
                    event.case_id,
                    json.dumps(event.object_correlation, ensure_ascii=False),
                    event.actor,
                    event.occurred_at.isoformat() if hasattr(event.occurred_at, "isoformat") else str(event.occurred_at),
                    json.dumps(event.payload, ensure_ascii=False),
                    None, _now_iso(),
                ),
            )
            return True
        except sqlite3.IntegrityError:
            return False

    def mark_event_processed(self, event_id: str) -> None:
        self.connect().execute(
            "UPDATE events SET processed_at = ? WHERE event_id = ?", (_now_iso(), event_id)
        )

    def get_events(self, case_id: str) -> List[sqlite3.Row]:
        return list(self.connect().execute(
            "SELECT * FROM events WHERE case_id = ? ORDER BY created_at, event_id", (case_id,)
        ))

    def unprocessed_events(self) -> List[sqlite3.Row]:
        return list(self.connect().execute(
            "SELECT * FROM events WHERE processed_at IS NULL ORDER BY created_at"
        ))

    # -------------------------------------------------------------- receipts
    def insert_receipt(self, receipt_id: str, action: ActionResult,
                       action_key: str, case_id: Optional[str],
                       goal_id: Optional[str], task_id: Optional[str]) -> bool:
        """Ghi receipt. Trả False nếu action_key đã tồn tại (chống thực thi trùng)."""
        conn = self.connect()
        try:
            conn.execute(
                "INSERT INTO action_receipts (receipt_id, action_id, action_type, action_key,"
                " case_id, goal_id, task_id, status, business_object_ids, outputs,"
                " error_code, retryable, created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    receipt_id, action.action_id, action.action_type, action_key,
                    case_id, goal_id, task_id, action.status.value,
                    json.dumps(action.business_object_ids, ensure_ascii=False),
                    json.dumps(action.outputs, ensure_ascii=False),
                    action.error_code, 1 if action.retryable else 0, _now_iso(),
                ),
            )
            return True
        except sqlite3.IntegrityError:
            return False

    def get_receipt(self, receipt_id: str) -> Optional[sqlite3.Row]:
        return self.connect().execute(
            "SELECT * FROM action_receipts WHERE receipt_id = ?", (receipt_id,)
        ).fetchone()

    def find_receipt_by_action_key(self, action_key: str) -> Optional[sqlite3.Row]:
        return self.connect().execute(
            "SELECT * FROM action_receipts WHERE action_key = ?", (action_key,)
        ).fetchone()

    def get_receipts(self, case_id: str) -> List[sqlite3.Row]:
        return list(self.connect().execute(
            "SELECT * FROM action_receipts WHERE case_id = ? ORDER BY created_at", (case_id,)
        ))

    # ------------------------------------------------------------ approvals
    def create_approval(self, approval: Approval, case_id: str,
                        context: Optional[dict] = None) -> str:
        self.connect().execute(
            "INSERT INTO approvals (approval_id, case_id, task_id, plan_revision,"
            " arguments_hash, policy_version, decision, actor, created_at, expires_at, decided_at, context)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                approval.approval_id, case_id, approval.task_id, approval.plan_revision,
                approval.arguments_hash, approval.policy_version,
                approval.decision.value if approval.decision else None,
                approval.actor, self.clock.now().isoformat() if self.clock else _now_iso(),
                approval.expires_at.isoformat() if approval.expires_at else None,
                approval.decided_at.isoformat() if approval.decided_at else None,
                json.dumps(context or {}, ensure_ascii=False),
            ),
        )
        return approval.approval_id

    def get_approval(self, approval_id: str) -> Optional[sqlite3.Row]:
        return self.connect().execute(
            "SELECT * FROM approvals WHERE approval_id = ?", (approval_id,)
        ).fetchone()

    def decide_approval(self, approval_id: str, decision: str, actor: str) -> None:
        row = self.get_approval(approval_id)
        if row is None:
            raise ValueError("Approval không tồn tại.")
        if decision not in ("approved", "rejected"):
            raise ValueError("Quyết định không hợp lệ.")
        now = self.clock.now() if self.clock else parse_iso(_now_iso())
        if row["expires_at"] and parse_iso(row["expires_at"]) <= now:
            raise ValueError("Phiếu duyệt đã hết hạn.")
        if row["decision"] is not None:
            raise ValueError("Phiếu đã được xử lý.")
        changed = self.connect().execute(
            "UPDATE approvals SET decision=?, actor=?, decided_at=? WHERE approval_id=? AND decision IS NULL"
            " AND EXISTS (SELECT 1 FROM tasks t JOIN cases c ON c.case_id=t.case_id"
            " WHERE t.task_id=approvals.task_id AND c.case_id=approvals.case_id"
            " AND c.plan_revision=approvals.plan_revision AND t.revision=c.plan_revision"
            " AND t.state='waiting' AND t.wait_reason='approval')",
            (decision, actor, now.isoformat(), approval_id),
        ).rowcount
        if not changed:
            raise ValueError("Phiếu không còn khớp tác vụ đang chờ hoặc phiên bản kế hoạch.")

    # ---------------------------------------------------------------- outbox
    def enqueue_outbox(self, outbox_id: str, case_id: str, recipient: str,
                       subject: str, body: str, notification_kind: str,
                       outcome_hash: str, inbound_msg_id: Optional[str] = None) -> bool:
        """Enqueue one reply, tied to its inbound email when available.

        The schema remains unique per case/result; ``inbound_msg_id`` lets the
        dispatcher distinguish a new customer email from a re-read of the same
        Gmail message.
        """
        conn = self.connect()
        try:
            conn.execute(
                "INSERT INTO outbox (outbox_id, case_id, recipient, subject, body,"
                " status, notification_kind, outcome_hash, attempts, created_at,"
                " inbound_msg_id) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (outbox_id, case_id, recipient, subject, body, "pending",
                 notification_kind, outcome_hash, 0, _now_iso(), inbound_msg_id),
            )
            return True
        except sqlite3.IntegrityError:
            return False

    def promote_pending_reply(self, outbox_id: str, subject: str, body: str,
                              outcome_hash: str) -> bool:
        """Replace an unsent acknowledgement while preserving its inbound message link."""
        cur = self.connect().execute(
            "UPDATE outbox SET notification_kind='result', subject=?, body=?,"
            " outcome_hash=?, created_at=?"
            " WHERE outbox_id=? AND notification_kind='reply' AND status='pending'"
            " AND attempts=0 AND last_error IS NULL",
            (subject, body, outcome_hash, _now_iso(), outbox_id),
        )
        return cur.rowcount == 1

    def update_outbox(self, outbox_id: str, status: str, last_error: Optional[str] = None,
                      *, gmail_thread_id: Optional[str] = None) -> None:
        self.connect().execute(
            "UPDATE outbox SET status=?, last_error=?, sent_at=?, gmail_thread_id=coalesce(?, gmail_thread_id)"
            " WHERE outbox_id=?",
            (status, last_error, _now_iso() if status == "sent" else None, gmail_thread_id, outbox_id),
        )

    def get_outbox(self, case_id: str) -> List[sqlite3.Row]:
        return list(self.connect().execute(
            "SELECT * FROM outbox WHERE case_id = ? ORDER BY created_at", (case_id,)
        ))

    # ---------------------------------------------------------- escalations
    def create_escalation(self, escalation_id: str, case_id: str,
                          reason_code: str, detail: str = "",
                          trace_refs: Optional[list] = None,
                          goal_id: Optional[str] = None,
                          next_step: str = "") -> None:
        """Ghi escalation record (idempotent theo (case, reason) - chạy lại
        không nhân đôi). Trace = receipts đã chạy -> nhân viên có đủ căn cứ."""
        import json as _json
        conn = self.connect()
        existing = conn.execute(
            "SELECT escalation_id FROM escalations WHERE case_id = ?"
            " AND reason_code = ? AND state = 'open'",
            (case_id, reason_code)).fetchone()
        if existing:
            conn.execute(
                "UPDATE escalations SET trace_refs = ?, detail = ?,"
                " goal_id = COALESCE(?, goal_id), updated_at = ?"
                " WHERE escalation_id = ?",
                (_json.dumps(trace_refs or []), detail, goal_id,
                 _now_iso(), existing["escalation_id"]))
            return
        conn.execute(
            "INSERT INTO escalations (escalation_id, case_id, goal_id, reason_code,"
            " detail, trace_refs, next_step, state, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (escalation_id, case_id, goal_id, reason_code, detail,
             _json.dumps(trace_refs or []), next_step, "open",
             _now_iso(), _now_iso()))

    def resolve_escalation(self, escalation_id: str) -> None:
        self.connect().execute(
            "UPDATE escalations SET state = 'resolved', resolved_at = ?"
            " WHERE escalation_id = ?",
            (_now_iso(), escalation_id))

    def open_escalations(self, case_id: str) -> List[sqlite3.Row]:
        return list(self.connect().execute(
            "SELECT * FROM escalations WHERE case_id = ? AND state = 'open'"
            " ORDER BY created_at", (case_id,)))

    # ------------------------------------------------------------- business
    def get_order(self, order_id: str) -> Optional[dict]:
        """Đọc order (tiện cho test/response)."""
        row = self.connect().execute(
            "SELECT * FROM orders WHERE order_id = ?", (order_id,)
        ).fetchone()
        return dict(row) if row else None

    def get_instance(self, instance_id: str) -> Optional[dict]:
        """Đọc website (lớp hosting - lớp nghiệp vụ duy nhất từ 06/11)."""
        row = self.connect().execute(
            "SELECT * FROM site_instances WHERE instance_id = ?", (instance_id,)
        ).fetchone()
        return dict(row) if row else None

    def count_orders(self, order_id: Optional[str] = None) -> int:
        """Số order (dùng để assert chống tạo trùng)."""
        if order_id:
            row = self.connect().execute(
                "SELECT COUNT(*) AS n FROM orders WHERE order_id = ?", (order_id,)
            ).fetchone()
        else:
            row = self.connect().execute("SELECT COUNT(*) AS n FROM orders").fetchone()
        return int(row["n"])

    def count_instances(self, customer_id: Optional[str] = None) -> int:
        """Số website (dùng để assert chống tạo trùng)."""
        if customer_id:
            row = self.connect().execute(
                "SELECT COUNT(*) AS n FROM site_instances WHERE customer_id = ?",
                (customer_id,),
            ).fetchone()
        else:
            row = self.connect().execute(
                "SELECT COUNT(*) AS n FROM site_instances").fetchone()
        return int(row["n"])

    # -------------------------------------------------------------- helpers
    def task_to_model(self, row: sqlite3.Row) -> WorkflowTask:
        return WorkflowTask(
            task_id=row["task_id"],
            goal_id=row["goal_id"],
            handler=row["handler"],
            arguments=_json_loads(row["arguments"], {}),
            depends_on=_json_loads(row["depends_on"], []),
            condition=row["condition"],
            state=TaskState(row["state"]),
            wait_reason=WaitReason(row["wait_reason"]) if row["wait_reason"] else None,
            wait_detail=row["wait_detail"],
            attempts=row["attempts"],
            result_ref=row["result_ref"],
            version=row["version"],
        )

    def receipt_to_action(self, row: sqlite3.Row) -> ActionResult:
        return ActionResult(
            action_id=row["action_id"],
            action_type=row["action_type"],
            status=ActionStatus(row["status"]),
            business_object_ids=_json_loads(row["business_object_ids"], []),
            outputs=_json_loads(row["outputs"], {}),
            error_code=row["error_code"],
            retryable=bool(row["retryable"]),
            receipt_id=row["receipt_id"],
        )

    def build_case_view(self, case_id: str) -> Optional[CaseView]:
        """Dựng CaseView từ DB. Trạng thái case SUY RA từ task, không lấy từ LLM."""
        case = self.get_case(case_id)
        if case is None:
            return None
        task_rows = self.get_tasks(case_id)
        tasks = [self.task_to_model(r) for r in task_rows]
        receipts = [self.receipt_to_action(r) for r in self.get_receipts(case_id)]
        goals = self.get_goals(case_id)

        goal_outcomes = []
        for g in goals:
            if g["state"] == "rejected":
                goal_outcomes.append(GoalOutcome(
                    goal_id=g["goal_id"], intent=g["intent"], status="rejected",
                    summary="ngoài phạm vi tự động", requires_customer_action=False,
                ))
                continue
            related = [t for t in tasks if t.goal_id == g["goal_id"]]
            succeeded = [t for t in related if t.state == TaskState.SUCCEEDED]
            waiting = [t for t in related if t.state == TaskState.WAITING]
            failed = [t for t in related if t.state in (TaskState.FAILED, TaskState.REJECTED)]
            skipped = [t for t in related if t.state == TaskState.SKIPPED]
            rec_ids = [r.receipt_id for r in receipts
                       if r.action_id and g["goal_id"] in str(r.outputs.get("goal_ids", []))]
            # §8: goal còn TASK MỞ/CHỜ -> "in_progress" (đang chạy, chưa kết thúc),
            # chỉ khi KHÔNG còn task mở mới phân loại succeeded/partial/failed.
            open_tasks = [x for x in related
                          if x.state in (TaskState.PENDING, TaskState.READY,
                                         TaskState.RUNNING, TaskState.WAITING,
                                         TaskState.RETRY_SCHEDULED)]
            if waiting or open_tasks:
                # còn chờ dữ liệu/sự kiện -> in_progress (kể cả 1 task đã xong)
                status = "in_progress"
            elif succeeded and not failed:
                status = "succeeded"
            elif succeeded and (failed or skipped):
                # đã kết thúc, có thành công có thất bại -> partial
                status = "partial"
            elif failed:
                status = "failed"
            elif skipped:
                status = "skipped"
            else:
                status = "pending"
            in_flight = status in ("in_progress", "waiting", "pending")
            goal_outcomes.append(GoalOutcome(
                goal_id=g["goal_id"],
                intent=g["intent"],
                status=status,
                summary="",
                requires_customer_action=bool(waiting) or in_flight,
                receipts=rec_ids,
            ))

        processing_state = self._derive_case_state(tasks, goal_outcomes)
        waits = [
            {
                "task_id": t.task_id,
                "goal_id": t.goal_id,
                "wait_reason": t.wait_reason.value if t.wait_reason else None,
                "detail": t.wait_detail or "",
            }
            for t in tasks if t.state == TaskState.WAITING
        ]

        statuses = {r["status"] for r in self.get_outbox(case_id)}
        delivery = (DeliveryState.PENDING if "pending" in statuses else
                    DeliveryState.FAILED if statuses & {"failed", "blocked"} else
                    DeliveryState.SENT if statuses & {"sent", "sent-sim"} else
                    DeliveryState(case["delivery_state"]))
        return CaseView(
            case_id=case_id,
            processing_state=processing_state,
            goal_outcomes=goal_outcomes,
            tasks=tasks,
            waits=waits,
            business_results=receipts,
            delivery_state=delivery,
            plan_revision=case["plan_revision"],
            created_at=case["created_at"],
            updated_at=case["updated_at"],
        )

    @staticmethod
    def _derive_case_state(tasks: List[WorkflowTask],
                           goals: List[GoalOutcome]) -> CaseState:
        """Case state suy ra từ task/goal. CHÚ Ý: all([]) == True -> phải xử lý riêng."""
        if not tasks:
            if goals and all(g.status == "rejected" for g in goals):
                return CaseState.REJECTED
            return CaseState.PROCESSING
        states = [t.state for t in tasks]
        if any(s == TaskState.WAITING for s in states):
            return CaseState.WAITING
        if any(s in (TaskState.READY, TaskState.RUNNING, TaskState.RETRY_SCHEDULED) for s in states):
            return CaseState.RUNNING
        if any(s == TaskState.PENDING for s in states):
            return CaseState.PROCESSING
        if all(s == TaskState.SUCCEEDED for s in states):
            return (CaseState.PARTIAL if any(g.status == "rejected" for g in goals)
                    else CaseState.COMPLETED)
        if all(s in (TaskState.SUCCEEDED, TaskState.SKIPPED) for s in states):
            # mọi goal bắt buộc trong phạm vi đều đạt hậu điều kiện
            if goals and all(g.status in ("succeeded", "skipped") for g in goals):
                return CaseState.COMPLETED
            return CaseState.PARTIAL
        if any(s == TaskState.SUCCEEDED for s in states):
            return CaseState.PARTIAL
        if any(s == TaskState.FAILED for s in states):
            return CaseState.FAILED
        if any(s == TaskState.REJECTED for s in states):
            return CaseState.REJECTED
        if any(s == TaskState.CANCELLED for s in states):
            return CaseState.CANCELLED
        return CaseState.PROCESSING
