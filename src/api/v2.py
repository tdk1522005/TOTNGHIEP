"""
API v2 (tài liệu bàn giao §14, §15): đọc / tạo / tiếp tục hồ sơ.

Endpoint (M1 - trace + điều phối):
- GET  /health
- GET  /orchestration/status                      tổng quan worker/DB
- GET  /orchestration/cases/{case_id}            xem case (goal/task/receipt/wait)
- POST /orchestration/cases/{case_id}/resume     chạy task đến hạn + event
- POST /cases                                    tạo case (M1: tạo goal có sẵn)
- POST /events/payment                           payment_simulator (bảo vệ bằng token)
- GET  /traces/{case_id}                         bằng chứng action (receipts)
- GET  /metrics/{case_id}                         số đo điều phối cơ bản

M2 sẽ nối /cases -> Understanding + Response. M1 tập trung orchestration.

Không in secret. Token payment_simulator đọc từ môi trường
DATN_SIMULATION_TOKEN (không ghi vào DB/source).
"""

import json
import os
from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, Header, HTTPException, Query
from pydantic import BaseModel

from ..models.v2 import DomainEvent
from ..storage.sqlite_store import SQLiteStore, new_id
from ..workflows.engine import OrchestrationEngine


class OrchestrationAPI:
    """Bọc store + engine thành endpoint đọc/trace (M1)."""

    def __init__(self, store: SQLiteStore, engine: OrchestrationEngine):
        self.store = store
        self.engine = engine

    # ------------------------------------------------------------- read
    def status(self) -> Dict[str, Any]:
        conn = self.store.connect()
        def n(q):
            return conn.execute(q).fetchone()[0]
        return {
            "db": "sqlite",
            "pending_cases": n("SELECT COUNT(*) FROM cases"),
            "open_tasks": n("SELECT COUNT(*) FROM tasks WHERE state IN"
                            " ('pending','ready','running','retry_scheduled')"),
            "waiting_tasks": n("SELECT COUNT(*) FROM tasks WHERE state='waiting'"),
            "unprocessed_events": n("SELECT COUNT(*) FROM events"
                                     " WHERE processed_at IS NULL"),
            "total_receipts": n("SELECT COUNT(*) FROM action_receipts"),
        }

    def case_view(self, case_id: str) -> Dict[str, Any]:
        view = self.store.build_case_view(case_id)
        return view.model_dump(mode="json") if view else None

    def trace(self, case_id: str, include_receipts: bool = True) -> Dict[str, Any]:
        """Bằng chứng action: receipts (đã thực thi) + waits (lý do chờ riêng).

        Trả state + bằng chứng, KHÔNG kèm JSON nội bộ LLM.
        """
        view = self.store.build_case_view(case_id)
        out: Dict[str, Any] = {
            "case_id": case_id,
            "state": view.processing_state.value if view else "unknown",
            "delivery_state": view.delivery_state.value if view else "unknown",
            "goals": [g.model_dump(mode="json") for g in view.goal_outcomes] if view else [],
            "tasks": [t.model_dump(mode="json") for t in view.tasks] if view else [],
            "waits": list(view.waits) if view else [],
        }
        if include_receipts:
            out["receipts"] = [r.model_dump(mode="json") for r in view.business_results] if view else []
        return out

    def metrics(self, case_id: str) -> Dict[str, Any]:
        """Số đo điều phối cơ bản cho case này."""
        conn = self.store.connect()
        def n(q, *args):
            return conn.execute(q, args).fetchone()[0] if args else \
                conn.execute(q).fetchone()[0]
        rows = conn.execute(
            "SELECT state, COUNT(*) FROM tasks WHERE case_id=? GROUP BY state",
            (case_id,)).fetchall()
        return {
            "case_id": case_id,
            "tasks_by_state": {r[0]: r[1] for r in rows},
            "waiting_tasks": n("SELECT COUNT(*) FROM tasks WHERE case_id=?"
                               " AND state='waiting'", case_id),
            "failed_tasks": n("SELECT COUNT(*) FROM tasks WHERE case_id=?"
                              " AND state='failed'", case_id),
            "succeeded_actions": n("SELECT COUNT(*) FROM action_receipts"
                                   " WHERE case_id=? AND status='succeeded'", case_id),
            "unprocessed_events": n("SELECT COUNT(*) FROM events"
                                    " WHERE case_id=? AND processed_at IS NULL", case_id),
        }

    # ----------------------------------------------------------- actions
    def resume_case(self, case_id: str) -> Dict[str, Any]:
        """Chạy task đến hạn + áp dụng event chưa xử lý (endpoint /resume)."""
        conn = self.store.connect()
        applied: List[str] = []
        for row in conn.execute(
            "SELECT * FROM events WHERE case_id=? AND processed_at IS NULL"
            " ORDER BY occurred_at", (case_id,)
        ).fetchall():
            ev = DomainEvent(
                event_id=row["event_id"], source=row["source"],
                external_event_id=row["external_event_id"], type=row["type"],
                case_id=case_id,
                object_correlation=json.loads(row["object_correlation"] or "{}"),
                actor=row["actor"],
                occurred_at=datetime.fromisoformat(row["occurred_at"]),
                payload=json.loads(row["payload"] or "{}"),
            )
            res = self.engine.resume_from_event(ev)
            applied.append(ev.event_id)
        traces = self.engine.run_due(case_id)
        return {
            "case_id": case_id,
            "events_applied": applied,
            "task_traces": traces,
            "state": self.store.build_case_view(case_id).processing_state.value,
        }

    def register_payment_event(self, payload: Dict[str, Any], token: Optional[str]) -> Dict:
        """payment_simulator (endpoint bảo vệ bằng token).

        Token đọc từ DATN_SIMULATION_TOKEN. Thiếu/không khớp -> 401.
        Không có token trong env -> từ chối (chưa chạy simulation).
        """
        expected = os.environ.get("DATN_SIMULATION_TOKEN", "").strip()
        if not expected:
            raise PermissionError("DATN_SIMULATION_TOKEN chưa cấu hình")
        if token != expected:
            raise PermissionError("token simulation không khớp")
        ev = DomainEvent(
            event_id=new_id("evt"), source="payment_simulator",
            external_event_id=payload.get("external_event_id") or new_id("ext"),
            type="payment.paid", case_id=payload["case_id"],
            actor="payment_simulator",
            occurred_at=self.store.clock.now(),
            payload={"order_id": payload["order_id"],
                     "amount_vnd": int(payload["amount_vnd"]),
                     "currency": payload.get("currency", "VND"),
                     "transaction_id": payload.get("transaction_id") or new_id("txn")},
        )
        ok = self.store.insert_event(ev)
        return {"event_id": ev.event_id, "inserted": ok,
                "note": "payment event đã ghi; worker sẽ áp dụng"
                        if ok else "event trùng (external_event_id) - đã bỏ qua"}


# ---------------------------------------------------------------- app
def build_app(store: SQLiteStore, engine: OrchestrationEngine) -> FastAPI:
    api = OrchestrationAPI(store, engine)
    app = FastAPI(title="Hosting Orchestration API v2", version="0.2-m1")

    @app.get("/health")
    def health():
        return {"status": "ok", "version": "v2-m1", "db": "sqlite"}

    @app.get("/orchestration/status")
    def status():
        return api.status()

    @app.get("/orchestration/cases/{case_id}")
    def get_case(case_id: str):
        view = api.case_view(case_id)
        if view is None:
            raise HTTPException(404, f"case không tồn tại: {case_id}")
        return view

    @app.get("/traces/{case_id}")
    def get_trace(case_id: str, include_receipts: bool = Query(True)):
        return api.trace(case_id, include_receipts)

    @app.get("/metrics/{case_id}")
    def get_metrics(case_id: str):
        return api.metrics(case_id)

    @app.post("/orchestration/cases/{case_id}/resume")
    def resume(case_id: str):
        return api.resume_case(case_id)

    # --- Định tuyến ý định (scope v2) -----------------------------------
    # Mainline = rules (tất định, offline). Jev arm bật qua DATN_JEV_ENABLED.
    @app.post("/intent/route")
    def route_intent(payload: Dict[str, Any]):
        """Phân loại email vào nhóm nghiệp vụ (order_purchase/tech_support/out_of_scope).

        Trả kèm `source` (rules | jev | rules_fallback) + `jev_reason` để biết
        arm Jev có thực sự chạy không - KHÔNG bịa kết quả.
        """
        from ..services.intent_router import IntentRouter
        router = IntentRouter(engine.settings)
        routed = router.route(payload.get("text", ""),
                              request_id=payload.get("request_id", ""))
        return routed.as_record()

    @app.get("/intent/criteria")
    def intent_criteria():
        """Mô tả tiêu chí phân loại (để đối chiếu khi đổi nhãn/scope)."""
        from ..services.decisions import INTENT_CRITERIA
        return {"criteria": INTENT_CRITERIA}

    @app.post("/events/payment")
    def payment(payload: Dict[str, Any],
                x_simulation_token: Optional[str] = Header(None)):
        try:
            return api.register_payment_event(payload, x_simulation_token)
        except PermissionError as e:
            raise HTTPException(401, str(e))

    # M1: tạo case tối giản (goal có sẵn) - M2 thay bằng Understanding
    # --- P3+P4: tạo case từ EMAIL THẬT (multi-intent) + draft phản hồi ---
    class CreateCaseEmailReq(BaseModel):
        sender: str
        text: str
        customer_id: Optional[str] = None
        draft_mode: str = "template"       # "template" (mặc định) | "llm"

    @app.post("/cases/email")
    def create_case_from_email(req: CreateCaseEmailReq):
        """P3: email -> N goal (multi-intent, entity tra DB) -> engine.
        P4: draft email phản hồi (skills 6 mẫu + constrained + grounding).

        Draft CHỈ xuất từ fact (receipts/DB), không từ lời khách; mọi câu
        claim phải map về fact, mọi con số phải có trong fact pool (grounding
        check). Trả kèm `sections` + `grounded` để audit."""
        from ..services.multi_intent import classify_segments, merge_goals
        from ..services.email_entities import extract_entities, attach_to_goals
        from ..services.email_skills import plan_email_response, load_skills
        from pathlib import Path
        goals = merge_goals(classify_segments(req.text).segments, new_id)
        ent = extract_entities(req.text, store, req.customer_id)
        attach_to_goals(goals, ent)
        # Khách NÓI RÕ muốn nâng gói (P3 trích được plan_id đích) -> pipeline
        # CHỈ ĐỊNH điều kiện nâng gói (tuần 10: condition do pipeline chỉ
        # định, không do engine tự đoán). Branch vẫn CHẠY THEO DB: nếu chẩn
        # đoán không phải QUOTA_EXCEEDED (hư đề) -> task SKIP, không có đơn.
        for g in goals:
            if g.intent.value == "tech_support" and g.entities.get("plan_id"):
                g.conditions.append("diagnosis_is=QUOTA_EXCEEDED")
        case_id = new_id("case")
        store.create_case(case_id, req.sender, customer_id=req.customer_id)
        engine.compile_and_store(case_id, goals)
        engine.run_due(case_id)
        view = store.build_case_view(case_id)
        skills = load_skills(Path("data/skills"))
        draft = plan_email_response(
            case_id, goals, view, view.business_results, skills,
            llm=None, draft_mode=req.draft_mode)
        return {
            "case_id": case_id,
            "state": view.processing_state.value,
            "goals": [g.model_dump() for g in goals],
            "email": draft.email,
            "grounded": draft.ok,
            "sections": [s.as_record() for s in draft.sections],
        }

    class CreateCaseReq(BaseModel):
        sender: str
        customer_id: Optional[str] = None
        goals: List[Dict[str, Any]]

    @app.post("/cases")
    def create_case(req: CreateCaseReq):
        from ..models.v2 import ExtractedGoal, IntentGroup
        case_id = new_id("case")
        store.create_case(case_id, req.sender, customer_id=req.customer_id)
        goals = [ExtractedGoal(
            goal_id=new_id("g"),
            intent=IntentGroup(g.get("intent", "unknown")),
            requested_action=g.get("action", ""),
            entities=g.get("entities", {}),
            conditions=g.get("conditions", []),
            constraints=g.get("constraints", []),
        ) for g in req.goals]
        engine.compile_and_store(case_id, goals)
        engine.run_due(case_id)
        return {"case_id": case_id,
                "state": store.build_case_view(case_id).processing_state.value}

    return app
