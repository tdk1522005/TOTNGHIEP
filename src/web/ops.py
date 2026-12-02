"""Web DIEU PHOI nhan vien (demo hoi dong, 17/11).

Kien truc: web CHIT ghi su kien vao DB (approvals / payment.paid);
AGENT (src/runtime/agent.py, dang chay) ap dung su kien o tick ke tiep.
Tach trach nhiem -> khong double-apply, khong can lock.

Chay (terminal rieng, dong DB voi agent):
    python -m src.web.ops --db data/runtime/demo.db --port 8001
Mo duyet: http://127.0.0.1:8001

API:
    GET  /api/cases              danh sach case + trang thai + chon so
    GET  /api/cases/{id}        chiet case: goals, tasks (pipeline),
                                waits, receipts, events, outbox
    GET  /api/approvals        danh sach approval dang cho
    POST /api/approvals/{id}/decide   {decision: approve|reject, actor}
    GET  /api/orders           don dang chot (payment pending)
    POST /api/payment/confirm  {order_id, actor, note}
                                -> event payment.paid + xac nhan tien
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from src.clock import get_clock, parse_iso
from src.config import Settings
from src.models.v2 import DomainEvent
from src.storage.sqlite_store import SQLiteStore, new_id
from src.workflows.engine import OrchestrationEngine

WEB_DIR = ROOT / "data" / "web"


def _build(app_ctx: dict, db_path: str) -> None:
    s = Settings(db_path=ROOT / db_path, clock_mode="system",
                environment="simulation")
    s.ensure_runtime_dir()
    store = SQLiteStore(s.db_path, get_clock(s))
    store.migrate()
    app_ctx["store"] = store
    app_ctx["engine"] = OrchestrationEngine(store, store.clock, s)


CTX: Dict[str, Any] = {}


# ------------------------------------------------------------- schemas
class DecideIn(BaseModel):
    decision: str          # approve | reject
    actor: str = "nv-web"
    note: str = ""


class PayIn(BaseModel):
    order_id: str
    actor: str = "nv-web"
    note: str = ""
    transaction_ref: str = ""   # so TK / ma chuyen khoan (ghi chu)

class RotIn(BaseModel):
    actor: str = "nv-web"
    note: str = ""


def _row_dict(r) -> Dict[str, Any]:
    return {k: r[k] for k in r.keys()}


def _approval_view(row, now) -> Dict[str, Any]:
    entry = _row_dict(row)
    entry["context"] = json.loads(entry.get("context") or "{}")
    expires = entry.get("expires_at")
    entry["actionable"] = (
        entry["decision"] is None and bool(expires) and parse_iso(expires) > now
        and entry["plan_revision"] == entry["current_revision"] == entry["task_revision"]
        and entry["task_state"] == "waiting" and entry["wait_reason"] == "approval"
    )
    return entry


APPROVAL_VIEW = (
    "SELECT ap.*, c.sender, c.plan_revision AS current_revision,"
    " t.revision AS task_revision, t.state AS task_state, t.wait_reason,"
    " t.handler AS action, t.wait_detail"
    " FROM approvals ap JOIN cases c ON c.case_id=ap.case_id"
    " JOIN tasks t ON t.task_id=ap.task_id"
)


def app(db_path: str = "data/runtime/demo.db") -> FastAPI:
    a = FastAPI(title="Dieu phoi nhan vien")
    _build(CTX, db_path)  # khoi tao ngay: TestClient va uvicorn deu chay

    # ---------------------------------------------------------- cases
    @a.get("/api/cases")
    def list_cases(limit: int = 40) -> Dict:
        conn = CTX["store"].connect()
        rows = conn.execute(
            "SELECT c.case_id, c.sender, c.customer_id, c.processing_state,"
            " c.created_at,"
            " (SELECT m.subject FROM case_messages cm JOIN messages m USING(message_id)"
            "  WHERE cm.case_id=c.case_id ORDER BY m.created_at LIMIT 1) subject,"
            " (SELECT count(*) FROM tasks t WHERE t.case_id=c.case_id) n_tasks,"
            " (SELECT count(*) FROM tasks t WHERE t.case_id=c.case_id"
            "  AND t.state='waiting') n_waiting,"
            " (SELECT count(*) FROM tasks t WHERE t.case_id=c.case_id"
            "  AND t.state IN ('pending','ready','running','waiting',"
            "   'retry_scheduled')) n_open,"
            " (SELECT group_concat(DISTINCT wait_reason) FROM tasks t WHERE t.case_id=c.case_id"
            "  AND t.state='waiting') wait_reasons,"
            " (SELECT handler FROM tasks t WHERE t.case_id=c.case_id"
            "  AND t.state='waiting' LIMIT 1) waiting_on"
            " FROM cases c ORDER BY c.created_at DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for r in rows:
            d = _row_dict(r)
            # summary goals (intent + requested action)
            gs = conn.execute("SELECT intent, requested_action FROM goals"
                              " WHERE case_id=? LIMIT 3", (d["case_id"],)).fetchall()
            d["goals"] = [_row_dict(g) for g in gs]
            # (27/11) Badge TRANG THAI dung gia tri SUY RA tu task (dong
            # _derive_case_state), khong dung cot cases.processing_state
            # (cot cu khong duoc cap nhat sau khi task chay het ->
            # hien 'processing' dung la bug hien thi).
            view = CTX["store"].build_case_view(d["case_id"])
            if view is not None:
                d["processing_state"] = view.processing_state.value
                d["delivery_state"] = view.delivery_state.value
            # TOA "CASE HOAN TAT" rieng: khong con task mo = da ket thuc
            # (0 task = OOT/khach moi -> con nhom Hoan tat, hien thi tu).
            d["done"] = (int(d.get("n_tasks") or 0) == 0
                         or int(d.get("n_open") or 0) == 0)
            out.append(d)
        return {"cases": out}

    @a.get("/api/cases/{case_id}")
    def case_detail(case_id: str) -> Dict:
        store = CTX["store"]
        view = store.build_case_view(case_id)
        if view is None:
            raise HTTPException(404, "case khong ton tai")
        conn = store.connect()
        case = _row_dict(conn.execute(
            "SELECT * FROM cases WHERE case_id=?", (case_id,)).fetchone())
        # tasks theo thu tu (pipeline)
        tasks = []
        for r in conn.execute("SELECT * FROM tasks WHERE case_id=?"
                              " ORDER BY created_at, task_id", (case_id,)):
            d = _row_dict(r)
            d["deps"] = json.loads(d.pop("depends_on") or "[]")
            tasks.append(d)
        receipts = [_row_dict(r) for r in store.get_receipts(case_id)]
        for rc in receipts:
            try:
                rc["outputs"] = json.loads(rc.get("outputs") or "{}")
            except Exception:
                pass
        events = [_row_dict(r) for r in store.get_events(case_id)]
        for ev in events:
            try:
                ev["payload"] = json.loads(ev.get("payload") or "{}")
            except Exception:
                pass
        outbox = [_row_dict(r) for r in store.get_outbox(case_id)]
        now = store.clock.now()
        approvals = [_approval_view(r, now) for r in conn.execute(
            APPROVAL_VIEW + " WHERE ap.case_id=?", (case_id,))]
        return {"case": case, "view": view.processing_state.value,
                "delivery": view.delivery_state.value,
                "goal_outcomes": [g.model_dump(mode="json") for g in view.goal_outcomes],
                "escalations": [_row_dict(r) for r in store.open_escalations(case_id)],
                "goals": [_row_dict(g) for g in store.get_goals(case_id)],
                "tasks": tasks, "receipts": receipts, "events": events,
                "outbox": outbox, "approvals": approvals}

    # ----------------------------------------------------- approvals
    @a.get("/api/approvals")
    def pending_approvals() -> Dict:
        store = CTX["store"]
        now = store.clock.now()
        rows = store.connect().execute(
            APPROVAL_VIEW + " WHERE ap.decision IS NULL"
            " AND julianday(ap.expires_at)>julianday(?) AND c.plan_revision=ap.plan_revision"
            " AND t.revision=c.plan_revision AND t.state='waiting' AND t.wait_reason='approval'"
            " ORDER BY ap.created_at DESC LIMIT 50", (now.isoformat(),))
        return {"pending": [_approval_view(r, now) for r in rows]}

    @a.post("/api/approvals/{approval_id}/decide")
    def decide(approval_id: str, body: DecideIn) -> Dict:
        store = CTX["store"]
        conn = store.connect()
        row = conn.execute("SELECT * FROM approvals WHERE approval_id=?",
                           (approval_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "approval khong ton tai")
        if row["decision"] is not None:
            raise HTTPException(409, "approval da duoc quyet dinh truoc do")
        if body.decision not in ("approve", "reject"):
            raise HTTPException(400, "decision phai la approve|reject")
        decision = "approved" if body.decision == "approve" else "rejected"
        # (1) ghi approval (idempotent) + (2) event cho agent ap dung
        ev = DomainEvent(
            event_id=new_id("evt"), source="web_ops",
            external_event_id=new_id("ext"), type="approval.decided",
            case_id=row["case_id"], actor=body.actor,
            occurred_at=store.clock.now(),
            payload={"approval_id": approval_id, "decision": decision,
                     "note": body.note})
        try:
            with store.transaction():
                store.decide_approval(approval_id, decision, body.actor)
                store.insert_event(ev)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        # Chay worker NGAY (1 vong) de demo thay kqua ngay lap tuc
        from src.worker import run_once
        res = run_once(store, CTX["engine"])
        state = store.build_case_view(row["case_id"]).processing_state.value
        return {"ok": True, "decision": decision, "case_state": state,
                "event_applied": res["events_applied"],
                "traces": res["task_traces"]}

    # -------------------------------------------------------- orders
    @a.get("/api/orders")
    def pending_orders() -> Dict:
        conn = CTX["store"].connect()
        rows = conn.execute(
            "SELECT o.order_id, o.customer_id, o.product_id, o.order_type,"
            " o.amount_vnd, o.status, c.email,"
            " (SELECT case_id FROM cases WHERE customer_id=o.customer_id"
            "  ORDER BY created_at DESC LIMIT 1) case_id"
            " FROM orders o LEFT JOIN customers c ON c.customer_id=o.customer_id"
            " WHERE o.status='awaiting_payment' ORDER BY o.created_at DESC"
            " LIMIT 50").fetchall()
        return {"orders": [_row_dict(r) for r in rows]}

    @a.get("/api/instances")
    def instances() -> Dict:
        """(27/11) DANH SACH ten mien hosting gia lap (site_instances) de
        nhan vien theo doi trang thai site (active/down/restarting) khi
        test cac truong hop Dieu phoi."""
        conn = CTX["store"].connect()
        rows = conn.execute(
            "SELECT i.instance_id, i.domain, i.status, i.plan_id,"
            " i.quota_used_pct, i.uptime_90d_pct, i.last_restart_at,"
            " i.restart_ready_at, c.email AS customer_email,"
            " cu.name AS customer_name"
            " FROM site_instances i"
            " LEFT JOIN contracts ct ON ct.contract_id = i.contract_id"
            " LEFT JOIN customers cu ON cu.customer_id = ct.customer_id"
            " LEFT JOIN customers c ON c.customer_id = i.customer_id"
            " ORDER BY i.created_at DESC").fetchall()
        out = []
        for r in rows:
            item = _row_dict(r)
            # Presentation-only shortcut to the local hosting storefront.
            # Keep domain/instance_id unchanged for orchestration and receipts.
            item["frontend_url"] = (
                f"http://127.0.0.1:8090/instances/{r['instance_id']}/")
            out.append(item)
        return {"instances": out}

    @a.post("/api/payment/confirm")
    @a.post("/api/payment/demo-confirm")
    def confirm_payment(body: PayIn) -> Dict:
        store = CTX["store"]
        conn = store.connect()
        o = conn.execute("SELECT * FROM orders WHERE order_id=?",
                         (body.order_id,)).fetchone()
        if o is None:
            raise HTTPException(404, "don khong ton tai")
        if o["status"] == "paid":
            return {"ok": True, "note": "don da thanh toan truoc do (idempotent)",
                    "order_id": body.order_id}
        case_id = conn.execute(
            "SELECT case_id FROM cases WHERE customer_id=? ORDER BY created_at DESC LIMIT 1",
            (o["customer_id"],)).fetchone()
        ev = DomainEvent(
            event_id=new_id("evt"), source="web_ops",
            external_event_id=new_id("ext"), type="payment.paid",
            case_id=case_id["case_id"] if case_id else None, actor=body.actor,
            occurred_at=store.clock.now(),
            payload={"order_id": body.order_id,
                     "amount_vnd": int(o["amount_vnd"]), "currency": "VND",
                     "transaction_id": body.transaction_ref or body.note or "transfer",
                     "confirmed_by": body.actor})
        store.insert_event(ev)
        from src.worker import run_once
        res = run_once(store, CTX["engine"])
        o2 = conn.execute("SELECT status FROM orders WHERE order_id=?",
                          (body.order_id,)).fetchone()
        # (quan he that: site_instances.contract_id = order_id)
        inst = conn.execute(
            "SELECT instance_id, status, plan_id FROM site_instances"
            " WHERE contract_id=?", (body.order_id,)).fetchone()
        return {"ok": True, "order_status": o2["status"] if o2 else "unknown",
                "instance": _row_dict(inst) if inst else None,
                "event_applied": res["events_applied"],
                "traces": res["task_traces"]}

    # ------------------------------------------------- dashboard (19/11)
    @a.get("/api/dashboard")
    def dashboard() -> Dict:
        """Tổng hợp hàng đợi cho web: bao nhiêu viêc dang cho + email
        khách bị chặn (khách không trong allowlist test -> chưa trả lời
        được; nhân viên xem nội dung + thêm khách vào allowlist/Utilisateurs)."""
        store = CTX["store"]
        conn = store.connect()
        n_approvals = conn.execute(
            "SELECT count(*) n FROM approvals WHERE decision IS NULL").fetchone()["n"]
        n_orders = conn.execute(
            "SELECT count(*) n FROM orders WHERE status='awaiting_payment'").fetchone()["n"]
        blocked = [_row_dict(r) for r in conn.execute(
            "SELECT o.outbox_id, o.case_id, o.recipient, o.subject,"
            " o.notification_kind, o.inbound_msg_id, o.last_error,"
            " c.sender, c.customer_id, c.created_at"
            " FROM outbox o LEFT JOIN cases c ON c.case_id=o.case_id"
            " WHERE o.status='blocked' ORDER BY o.created_at DESC LIMIT 50")]
        return {"counts": {"approvals": n_approvals,
                           "orders": n_orders,
                           "blocked_emails": len(blocked)},
                "blocked_emails": blocked,
                "cases": [dict(x) for x in
                          (list_cases(limit=40).get("cases", []))] }

    @a.get("/api/blocked_emails/{outbox_id}")
    def blocked_email_body(outbox_id: str) -> Dict:
        """Nội dung email CHUẨN BỊ gửi khách (draft) - để nhân viên xem
        trước khi cho phép gửi (thêm khách vào allowlist test)."""
        conn = CTX["store"].connect()
        row = conn.execute(
            "SELECT o.outbox_id, o.case_id, o.recipient, o.subject, o.body,"
            " o.notification_kind, c.sender FROM outbox o"
            " LEFT JOIN cases c ON c.case_id=o.case_id"
            " WHERE o.outbox_id=? AND o.status='blocked'", (outbox_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "outbox khong ton tai hoac da gui")
        return _row_dict(row)

    # -------------------------------------------------------- credentials
    @a.get("/api/credentials")
    def list_credentials() -> Dict:
        """Tài khoản quản trị đã cấp (customer, email, change_count, actor
        lần đổi cuối). KHÔNG bao giờ trả password_hash/salt (chỉ metadata)."""
        from src.business.credentials import CredentialService
        svc = CredentialService(CTX["store"], CTX["store"].clock)
        rows = CTX["store"].connect().execute(
            "SELECT cc.credential_id, cc.customer_id, cc.email, cc.issued_at,"
            " cc.change_count, cc.last_changed_at, cc.status,"
            " c.name customer_name,"
            " (SELECT actor FROM credential_changes WHERE credential_id = cc.credential_id"
            "  ORDER BY changed_at DESC LIMIT 1) last_actor"
            " FROM customer_credentials cc"
            " LEFT JOIN customers c ON c.customer_id = cc.customer_id"
            " ORDER BY cc.issued_at DESC LIMIT 100").fetchall()
        return {"credentials": [_row_dict(r) for r in rows]}

    @a.post("/api/credentials/{credential_id}/rotate")
    def rotate_password(credential_id: str, body: RotIn) -> Dict:
        """Nhân viên RESET mật khẩu (quên mật khẩu / sự cố bảo mật).
        Mật khẩu MỚI ngẫu nhiên trả 1 lần trong response; hệ thống gợi ý
        gửi cho khách qua kênh hỗ trợ. Ghi audit actor='nv-web'."""
        from src.business.credentials import CredentialService
        svc = CredentialService(CTX["store"], CTX["store"].clock)
        r = svc.rotate_password(credential_id, actor=body.actor)
        if not r["ok"]:
            raise HTTPException(404, r.get("error_code", "loi"))
        row = CTX["store"].connect().execute(
            "SELECT email FROM customer_credentials WHERE credential_id=?",
            (credential_id,)).fetchone()
        return {"ok": True, "credential_id": credential_id,
                "new_password": r.get("password"),
                "email": row["email"] if row else None,
                "note": "gui mat khau moi cho khach qua kênh hỗ trợ"
                        " (email do he thong soạn)"}

    # -------------------------------------------------------- page
    @a.get("/")
    def page() -> FileResponse:
        f = WEB_DIR / "ops.html"
        if not f.exists():
            raise HTTPException(500, "thieu trang ops.html")
        return FileResponse(f)

    @a.get("/api/health")
    def health() -> Dict:
        return {"ok": True, "db": str(CTX["store"].db_path)}

    return a


def main(argv: Optional[list] = None) -> int:
    ap = argparse.ArgumentParser(description="Web Dieu phoi nhan vien")
    ap.add_argument("--db", default="data/runtime/demo.db")
    ap.add_argument("--port", type=int, default=8001)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args(argv)
    import uvicorn
    a = app(args.db)
    print(f"[ops] web Dieu phoi: http://{args.host}:{args.port}  (db: {args.db})", flush=True)
    print(f"[ops] mo duyet:   http://{args.host}:{args.port}", flush=True)
    uvicorn.run(a, host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
