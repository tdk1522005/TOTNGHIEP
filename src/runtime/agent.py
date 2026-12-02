"""
Orchestration Agent CHẠY THẬT (sản phẩm, không phải lệnh test lẻ).

Đây là runtime của đồ án: 1 tiến trình liên tục "hiểu + kiểm chứng + điều
phối" yêu cầu doanh nghiệp qua email (Gmail thật hoac inbox mock) và
THông báo kết quả thật sự cho khách khi hệ thống đã xử lý xong (SLA hêt han,
duyet/từ chổi restore, chon doan that bai).

Luồng 1 tick:
  1. INGEST   - doc email chua xu ly tu inbox (Gmail/Mock) -> MailProcessor
                (P3 hieu y + entity + engine compile/run -> reply ban dau ra
                outbox 'reply').
  2. WORKER   - ap dung event chua xu ly (thanh toan / duyet / tu choi) +
                chay task DEN HAN (restart qua cua so SLA -> hoiu kiem).
  3. NOTIFY   - moi case da RAT TRANG THAI KET (completed/partial/failed,
                khong con task mo, va khong phai OOT tinh thuan) -> soi email
                KET QUA grounded (verdict/trang thai that) ra outbox 'result'.
                Idempotent: UNIQUE(case,kind,hash) -> chay lai khong gui trùng.
  4. DISPATCH - gui het outbox pending (Gmail THAT chan boi allowlist / mock
                chi 'sent-sim').

Van de: email 'reply' chuan roi NHUNG khong bao ket qua; agent lam phan
'bao ket qua' de dong van khép voong.

CHAT (mock, 0 mang, 0 token) de xem toan van khép:
    python -m src.runtime.agent --mode mock --db data/runtime/agent_mock.db \
        --register minh@example.vn:shop-minh.vn:down --limit 3
CHAT THAT (can GMAIL_REFRESH_TOKEN + allowlist):
    python -m src.runtime.agent --mode gmail --db data/runtime/datn.db \
        --register KHACH@...:DOMAIN.vn:down --poll 20
"""
from __future__ import annotations

import sys
import time
from typing import List, Optional

from ..clock import get_clock
from ..config import Settings
from ..models.v2 import ExtractedGoal, IntentGroup, TaskState
from ..services.decisions import JevArm
from ..services.email_skills import load_skills, plan_email_response
from ..services.inbox import EmailMessage, Inbox, MockInbox
from ..services.jev_multi import JevMultiArm
from ..services.mail_pipeline import MailProcessor
from ..services.outbox_dispatcher import OutboxDispatcher
from ..storage.sqlite_store import SQLiteStore, new_id
from ..workflows.engine import OrchestrationEngine
from ..workflows import templates as _templates


# Trang thai KET cua case (khong con task mo) -> co ket qua de thong bao.
_TERMINAL_STATES = {"completed", "partial", "failed", "rejected"}
_GMAIL_QWEN_MODEL = "qwen2.5:3b"
_GMAIL_MODELS = {
    "jev_enabled": True,
    "jev_multi_enabled": True,
    "require_jev_routing": True,
    "reranker_mode": "jev",
    "llm_provider": "ollama",
    "llm_model": _GMAIL_QWEN_MODEL,
    "draft_mode": "llm",
}


def _check_gmail_models(settings: Settings) -> None:
    """Check local model prerequisites before opening the DB or polling Gmail."""
    if not (settings.jev_api_key or "").strip():
        raise RuntimeError("Thieu TYPESAFE_API_KEY hoac DATN_JEV_API_KEY.")
    if not (settings.kb_dir / "index.json").is_file():
        raise RuntimeError("Thieu chi muc kho tri thuc index.json.")
    try:
        from typesafe_sdk import Choice, Noul, Score, TypeSafeClient
    except ImportError as exc:
        raise RuntimeError("Khong nap duoc SDK TypeSafe cho Jev.") from exc
    try:
        from ollama import Client
        models = Client(host=settings.llm_base_url, timeout=5).list().models
    except Exception as exc:
        raise RuntimeError(f"Khong kiem tra duoc Ollama ({type(exc).__name__}).") from exc
    if not any(model.model == _GMAIL_QWEN_MODEL for model in models):
        raise RuntimeError(f"Ollama chua co model {_GMAIL_QWEN_MODEL}.")


def _gmail_model_check(draft: dict, trace: Optional[dict] = None) -> dict:
    failed = []
    if trace is not None:
        multi = trace.get("intent_multi", {})
        if not multi.get("available") or multi.get("branch_failures"):
            failed.append("jev_multi_intent")
        retrieval = trace.get("retrieval", [])
        if not retrieval or any(row.get("rerank", {}).get("actual_arm") != "jev" for row in retrieval):
            failed.append("jev_score")
    if (draft.get("provider") != "ollama" or draft.get("model") != _GMAIL_QWEN_MODEL
            or draft.get("actual_arm") != "llm"):
        failed.append("qwen_draft")
    return {"status": "fail" if failed else "pass", "failed_components": failed}


class OrchestrationAgent:
    """Agent dieu phoi lien tuc (1 worker). Inbox (mock|gmail) -> ... -> outbox."""

    def __init__(self, settings: Settings, inbox: Inbox,
                 skills_dir, register=None):
        self.settings = settings
        self.clock = get_clock(settings)
        self.store = SQLiteStore(settings.db_path, self.clock)
        self.store.migrate()
        if register:
            _apply_register(self.store, self.clock, register)
        self.engine = OrchestrationEngine(self.store, self.clock, settings)
        self.inbox = inbox
        # Jev arm THẬT cho pipeline (intent advisory + grounding + rerank E3).
        # Key qua .env (config.py); không key -> arm tự degrade + ghi lý do,
        # không bịa. Offline test vẫn inject fake qua MailProcessor.jev.
        jev = JevArm(settings)
        jev_multi = (JevMultiArm(settings, client=jev.client)
                     if settings.jev_enabled and settings.jev_multi_enabled else None)
        self.mp = MailProcessor(self.store, self.engine, self.inbox,
                                jev=jev, jev_multi=jev_multi,
                                jev_enabled=settings.jev_enabled,
                                skills_dir=skills_dir, settings=settings)
        # backend = INBOX ADAPTER (co send_email), KHÔNG phai method
        # 'self.inbox.send_email' (function object -> dispatcher loi
        # "'function' object has no attribute 'send_email'").
        has_send = hasattr(self.inbox, "send_email")
        self.dispatcher = OutboxDispatcher(
            self.store,
            backend=self.inbox if has_send else None,
            allowlist=self.settings.test_recipient_list,
            mode="gmail" if has_send else "mock",
        )
        # Theo doi: case MỞ (con task chan) de gui email ket qua du,
        # khong que toan bo 69 case cu trong DB.
        open_rows = self.store.connect().execute(
            "SELECT c.case_id FROM cases c"
            " WHERE c.processing_state IN ('processing','running','waiting')"
            " AND EXISTS (SELECT 1 FROM tasks t WHERE t.case_id = c.case_id"
            " AND t.state IN ('pending','ready','running','waiting',"
            " 'retry_scheduled')) OR EXISTS (SELECT 1 FROM outbox o WHERE o.case_id=c.case_id"
            " AND o.status IN ('pending','failed'))").fetchall()
        self._seen_cases: set = {r["case_id"] for r in open_rows}
        # Message IDs đã xem trong process; outbox.inbound_msg_id là lớp bền vững.
        self._ingested: set = set()
        self._model_retry_at: dict[str, float] = {}

    def _is_already_ingested(self, m) -> bool:
        """Dedup BEN VUNG qua outbox.inbound_msg_id (1 email = 1 luong).

        Gmail label 'da xu ly' co the cham (eventual consistency) -> poll
        sau van tra lai email cu. Neu no da co outbox (reply/oot) luon
        theo inbound_msg_id -> BI (khong tao case thuc 2 lan).
        """
        row = self.store.connect().execute(
            "SELECT 1 FROM outbox WHERE inbound_msg_id = ? LIMIT 1",
            (m.msg_id,)).fetchone()
        return row is not None or m.msg_id in self._ingested

    # ------------------------------------------------------------- tick
    def tick(self) -> dict:
        """1 vong: ingest -> worker -> notify ket qua -> dispatch."""
        out = {"ingested": 0, "skipped": 0, "events": 0, "traces": 0,
               "results": 0, "sent": 0, "failed": 0, "blocked": 0}

        # 1) INGEST (moi email MOI: chua co outbox + chua chay phien nay)
        try:
            unread = self.inbox.list_unread()
        except Exception as e:
            # (17/11) Loi inbox (token Gmail het han, mat net...) -> log +
            # tiep tuc tick (worker/outbox van chay), KHONG crash toan agent.
            # Dedup ben vung qua outbox -> login lai thi tick sau thu duoc
            # email moi (email cu da co outbox -> bo, khong tai tao case).
            out["inbox_error"] = str(e)[:200]
            print(f"  [inbox] loi doc, tich tiep: {out['inbox_error']}",
                  file=sys.stderr)
            unread = []
        for m in unread:
            if (self._model_retry_at.get(m.msg_id, 0) > time.monotonic()
                    or self._is_already_ingested(m)):
                out["skipped"] += 1
                continue
            print(f"  [inbox] da doc thu tu {m.sender}, dang phan tich", flush=True)
            rec = self.mp.process_one(m)
            if rec.status == "model_deferred":
                self._model_retry_at[m.msg_id] = time.monotonic() + self.settings.retry_delay_seconds
                print(f"  [ingest] chờ thử lại: {rec.retrieval_trace['failed_component']}",
                      file=sys.stderr, flush=True)
                continue
            self._model_retry_at.pop(m.msg_id, None)
            out["ingested"] += 1
            # (case_id: inbox.case_for; unknown_sender khong co case)
            cid = rec.case_id or self.inbox.case_for(m.msg_id)
            if cid:
                self._seen_cases.add(cid)
            self._ingested.add(m.msg_id)
            print(f"  [ingest] {m.sender} | status={rec.status} case={rec.case_id}")
            if cid and rec.status == "processed":
                trace = rec.retrieval_trace
                kind = trace.get("notification_kind", "reply")
                if kind == "result":
                    out["results"] += 1
                if self.settings.email_backend == "gmail":
                    self._save_model_check(cid, kind, _gmail_model_check(trace.get("draft", {}), trace))
            if rec.status == "unknown_sender":
                # (17/11) Gop loi: demo.db moi (reset) chi co customer seed;
                # khach Gmail that chua dang ky -> huong dan su dung --register
                # (tao customer + bo hosting demo de email co so that).
                print(f"  [ingest] ' {m.sender} chua dang ky trong he thong."
                      f" Chay lai voi --register {m.sender}:<ten-web>:<trang-thai>")
                print(f"           (trang-thai: down|active|restarting -"
                      f" tu chon de email tra loi CO SO that)")

        # 2) WORKER (event + task den han)
        from ..worker import _process_once
        res = _process_once(self.engine, self.store)
        out["events"] = res["events_applied"]
        out["traces"] = res["task_traces"]

        # 3) NOTIFY (moi case terminal co ket that -> email ket qua)
        out["results"] += self._notify_results()

        # 4) DISPATCH (gui outbox pending; retry cac 'failed' cu de khach
        # nhan duoc email bat luc he thong dang chan; loi in ra, khong im lang)
        for cid in list(self._seen_cases):
            r = self.dispatcher.dispatch_case(cid, retry_failed=True)
            out["sent"] += r["sent"] + r["sent_sim"]
            out["failed"] += r["failed"]
            out["blocked"] += r["blocked"]
            for d in r["detail"]:
                st = d["status"]
                if st in ("sent", "sent-sim"):
                    print(f"  [outbox] {cid} {st}"
                          + (f" -> gmail_msg {d.get('gmail_msg_id','')}"
                             if st == "sent" else ""))
                elif st == "blocked":
                    print(f"  [outbox] {cid} BLOCKED: {d.get('reason','')}")
                elif st == "failed":
                    print(f"  [outbox] {cid} FAILED: {d.get('error','')}"
                          f" | {d.get('reason','')}")
        return out

    def _save_model_check(self, case_id: str, kind: str, check: dict) -> None:
        self.mp.persist_case_trace(case_id, check, key=f"model_check_{kind}")
        details = ", ".join(check["failed_components"])
        print(f"  [model-check] {case_id} {kind}: {check['status'].upper()} {details}".rstrip())

    # ---------------------------------------------------- notify ket qua
    def _notify_results(self) -> int:
        """Tao email KET QUA (grounded) cho moi case da ket + chua co result.

        Mỗi ca chỉ xếp hàng một email kết quả.
        """
        conn = self.store.connect()
        result_query = ("SELECT 1 FROM outbox WHERE case_id = ? AND "
                        "notification_kind = 'result' LIMIT 1")
        # Chi xem case do agent da ingest/duoc worker theo doi trong phien.
        # Khong quet toan bo DB (tranh tao lai 19 result cho case cu).
        n = 0
        for cid in list(self._seen_cases):
            if cid in ("", "__unknown__"):
                continue
            if conn.execute(result_query, (cid,)).fetchone():
                continue
            view = self.store.build_case_view(cid)
            if view is None:
                continue
            if view.processing_state.value not in _TERMINAL_STATES:
                continue
            # OOT tinh thuan (moi goal rejected) -> da gui 'oot', khong gui 'result'
            if view.goal_outcomes and all(
                    g.status == "rejected" for g in view.goal_outcomes):
                continue
            goals = self._goals_from_db(cid)
            # (19/11) email_kind='result': skill result_summary (truy vet
            # quy trinh da thuc hien) - khac 'reply' (ke hoach se lam)
            # de khach nhin thay he thong DA DIEU PHOI, khong phai chatbot.
            draft = plan_email_response(cid, goals, view,
                                        view.business_results,
                                        self.mp.skills,
                                        llm=self.mp.draft_llm,
                                        draft_mode=self.mp.draft_mode,
                                        email_kind="result")
            revision = view.plan_revision or 1
            ohash = OutboxDispatcher.outcome_hash(
                cid, revision, "result", draft.email)
            # Keep internal case IDs out of the result subject.
            subject = ("Ket qua xu ly: yeu cau duoc dieu phoi hoan tat"
                       if view.processing_state.value == "completed"
                       else "Cap nhat xu ly yeu cau hosting")
            case_row = self.store.get_case(cid)
            recipient = case_row["sender"] if case_row else ""
            if not recipient:
                continue
            # Check again under the write lock: two drafts can have different bodies.
            with self.store.transaction() as write_conn:
                if write_conn.execute(result_query, (cid,)).fetchone():
                    continue
                # A fast task can finish before this tick dispatches the acknowledgement.
                # Preserve pending questions, which are specific to the inbound message.
                pending = write_conn.execute(
                    "SELECT o.outbox_id FROM outbox o JOIN processing_traces t"
                    " ON t.case_id=o.case_id AND t.inbound_msg_id=o.inbound_msg_id"
                    " WHERE o.case_id=? AND o.recipient=? AND o.notification_kind='reply'"
                    " AND o.status='pending' AND o.attempts=0 AND o.last_error IS NULL"
                    " AND COALESCE(json_array_length(t.trace_json,"
                    " '$.intent_multi.needs_confirmation'), 0)=0",
                    (cid, recipient),
                ).fetchall()
                promoted = len(pending) == 1 and self.store.promote_pending_reply(
                    pending[0]["outbox_id"], subject, draft.email, ohash)
                added = promoted or self.store.enqueue_outbox(
                    new_id("out"), cid, recipient, subject, draft.email,
                    "result", ohash, inbound_msg_id=None)
                if added:
                    draft_trace = self.mp.draft_arm_trace(draft)
                    if promoted:
                        draft_trace["replaced_pending_reply"] = True
                    self.mp.persist_case_trace(cid, draft_trace, key="result_draft")
                    if self.settings.email_backend == "gmail":
                        self._save_model_check(cid, "result", _gmail_model_check(draft_trace))
            self._seen_cases.add(cid)
            n += 1 if added else 0
        return n

    def _goals_from_db(self, case_id: str) -> List[ExtractedGoal]:
        import json
        rows = self.store.get_goals(case_id)
        out = []
        for r in rows:
            try:
                intent = IntentGroup(r["intent"])
            except Exception:
                intent = IntentGroup.UNKNOWN
            ra = r["requested_action"] if "requested_action" in r.keys() else ""
            out.append(ExtractedGoal(
                goal_id=r["goal_id"], intent=intent,
                requested_action=ra or "",
                entities=json.loads(r["entities"] or "{}"),
                conditions=json.loads(r["conditions"] or "[]"),
                constraints=json.loads(r["constraints"] or "[]"),
            ))
        return out

    # ------------------------------------------------------------- loop
    def run(self, poll_seconds: float = 5.0, max_ticks: Optional[int] = None) -> int:
        """Chay lien tuc (Ctrl+C de dung). max_ticks = None -> cho den khi dung.

        'Chung minh toan van khép': moi tick co su xuat xuat (email moi /
        event / task den han / ket qua) -> tiep tuc; 2 tick lien tuc khong
        su xuat xuat -> idle (demo du, dung).
        """
        tick = 0
        idle = 0
        _last_waits: List[str] = []   # (17/11) ghi nhan tap waiting cuoi
        print("[agent] chay lien tuc (Ctrl+C de dung) "
              f"poll={poll_seconds}s")
        try:
            while True:
                out = self.tick()
                tick += 1
                busy = out["ingested"] or out["events"] or out["traces"] \
                    or out["results"] or out["sent"]
                if busy:
                    idle = 0
                    print(f"[agent] tick#{tick} {out}")
                else:
                    idle += 1
                    # (17/11) IM LANG khi khong thay doi: chi in khi
                    # (a) lan dau idle, (b) tap waiting thay doi,
                    # (c) "tim" moi 10 tick (chung to agent van song).
                    waiting = self._describe_waits()
                    changed = (idle == 1
                               or (waiting and waiting != _last_waits)
                               or (out["failed"] or out["blocked"])
                               or idle % 10 == 0)
                    if waiting:
                        _last_waits[:] = waiting
                    if changed:
                        if waiting:
                            print(f"[agent] tick#{tick} doi: " +
                                  "; ".join(waiting) +
                                  (" ..." if len(waiting) >= 6 else ""))
                        elif out["failed"] or out["blocked"]:
                            print(f"[agent] tick#{tick} idle: {out['failed']} "
                                  f"email failed / {out['blocked']} blocked (xem [outbox])")
                        else:
                            print(f"[agent] tick#{tick} ... van chay, khong viec moi")
                if max_ticks is not None and tick >= max_ticks:
                    break
                time.sleep(poll_seconds)
        except KeyboardInterrupt:
            print("\n[agent] dung.")
        finally:
            self.store.close()
        return tick

    def _describe_waits(self) -> List[str]:
        """Mô tả ngắn các task CHỜ của các case AGENT ĐANG THEO DÕI.

        (17/11 FIX spam log) Cu quet TOAN BO DB (69 case cu -> in hang
        chuc muc sap lap). Bay gio chi case trong self._seen_cases + gop
        theo loai (SLA/duyet/thanh toan/thong tin) + gioi han 6 muc.
        """
        if not self._seen_cases:
            return []
        ph = ",".join("?" * len(self._seen_cases))
        rows = self.store.connect().execute(
            "SELECT t.wait_reason, t.wait_detail, t.handler, t.case_id"
            " FROM tasks t WHERE t.state='waiting' AND t.case_id IN (" + ph + ")",
            tuple(self._seen_cases)).fetchall()
        out: List[str] = []
        for r in rows:
            reason = r["wait_reason"] or ""
            if reason == "dependency" and r["handler"] == "hosting.service.restart":
                tag = "SLA restart"
            elif reason == "approval":
                tag = "chờ DUYET nhân viên"
            elif reason == "payment":
                tag = "chờ THANH TOÁN"
            elif reason == "customer_info":
                tag = "chờ THÔNG TIN KHÁCH"
            else:
                tag = f"chờ {reason or 'phụ thuộc'}"
            detail = (r["wait_detail"] or "").split(",")[0][:30]
            item = f"{tag} @ {r['case_id'][:12]}"
            if detail:
                item += f" ({detail})"
            if item not in out:
                out.append(item)
            if len(out) >= 6:
                break
        return out

    def stop(self) -> None:
        self.store.close()


def _apply_register(store: SQLiteStore, clock, specs: List[str]) -> None:
    """--register EMAIL[:DOMAIN[:STATUS]]: tao customer (+ hosting set) idempotent.

    Dong nhat: sha256(email) -> KH-TEST co dinh (khac hash() bi salt theo buoi).
    DOMAIN (+ tu chon STATUS=down|active|restarting): tao tron bo hosting
    (contract con hieu luc + instance + domain) de email tra loi CO SO that.
    """
    import hashlib
    from datetime import timedelta
    conn = store.connect()
    now = clock.now()
    for spec in specs:
        parts = spec.split(":")
        email = parts[0].strip()
        domain = parts[1].strip() if len(parts) > 1 and parts[1] else None
        status = (parts[2].strip() if len(parts) > 2 else "down").lower()
        assert status in ("down", "active", "restarting"), \
            f"status phai down|active|restarting: {status!r}"
        h = int(hashlib.sha256(email.encode()).hexdigest(), 16)
        cid = f"KH-TEST-{h % 9000 + 1000}"
        conn.execute(
            "INSERT OR IGNORE INTO customers (customer_id, name, email, phone,"
            " created_at) VALUES (?,?,?,?,?)",
            (cid, f"Khach test ({email})", email, None, now.isoformat()))
        print(f"[agent] dang ky {email} -> {cid}")
        if domain:
            inst = f"INST-T-{cid[-4:]}-{h % 97:02d}"
            hd = f"HD-T-{cid[-4:]}"
            ssl_expires = (now + timedelta(days=90)).isoformat()
            now_iso = now.isoformat()
            conn.execute(
                "INSERT OR IGNORE INTO contracts (contract_id, customer_id,"
                " service_type, start_date, end_date, status, monthly_fee,"
                " auto_renew, created_at) VALUES (?,?,?,?,?,?,?,0,?)",
                (hd, cid, "cloud_hosting",
                 (now - timedelta(days=30)).isoformat(),
                 (now + timedelta(days=180)).isoformat(),
                 "active", 450000, now_iso))
            quota = 60 if status == "down" else 25
            conn.execute(
                "INSERT OR IGNORE INTO site_instances (instance_id,"
                " contract_id, customer_id, plan_id, domain, status,"
                " ssl_expires_at, quota_used_pct, quota_limit_mb, site_limit,"
                " uptime_90d_pct, last_restart_at, restart_ready_at,"
                " last_backup_at, restored_at, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,5,99.2,?,?,?,?,?,?)",
                (inst, hd, cid, "HOST-PRO", domain, status, ssl_expires,
                 quota, 51200, None, None, None, None, now_iso, now_iso))
            conn.execute(
                "INSERT OR IGNORE INTO site_domains (domain, instance_id,"
                " customer_id, registered_at) VALUES (?,?,?,?)",
                (domain, inst, cid, now_iso))
            # (16/11) Chay lai --register phai DAT LAI trang thai demo
            # (INSERT OR IGNORE khong cap nhat dong co san -> web bi
            # giu 'restarting' cu, demo mat dong nhat).
            conn.execute(
                "UPDATE site_instances SET status=?, updated_at=?"
                " WHERE instance_id=?", (status, now_iso, inst))
            print(f"[agent] + hosting set {domain} -> {inst} "
                  f"({status}, HOST-PRO)")


def _make_inbox(mode: str, sample: List[EmailMessage]):
    if mode == "gmail":
        from ..services.gmail_adapter import make_gmail_from_env, GmailError
        try:
            return make_gmail_from_env()
        except GmailError as e:
            print(f"[agent] THEO Gmail: {e}")
            print("  -> chay: python -m scripts.gmail_oauth --login"
                  " va dat GMAIL_REFRESH_TOKEN")
            raise
    # mock (mac dinh): inbox tu mau (de chung minh toan van khép, 0 mang)
    return MockInbox(sample or [])


def main(argv: Optional[List[str]] = None) -> int:
    import argparse
    from pathlib import Path
    ap = argparse.ArgumentParser(description="Orchestration agent (chay that)")
    ap.add_argument("--mode", choices=["mock", "gmail"], default="mock")
    ap.add_argument("--db", default="data/runtime/datn.db")
    ap.add_argument("--register", action="append", default=[],
                    metavar="EMAIL[:DOMAIN[:STATUS]]",
                    help="dang ky khach hang (+ hosting set) vao DB, idempotent")
    ap.add_argument("--poll", type=float, default=10.0,
                    help="giay moi tick (mac dinh 10s)")
    ap.add_argument("--once", action="store_true",
                    help="chi 1 tick (demo/nhan vien kiem tra), roi tung")
    ap.add_argument("--no-seed", action="store_true",
                    help="khong seed fixture (dung DB da co)")
    ap.add_argument("--limit-ticks", type=int, default=None,
                    help="gioi so tick (demo toan van khép roi dung)")
    ap.add_argument("--check-models", action="store_true",
                    help="kiem tra model bat buoc cho Gmail roi thoat")
    args = ap.parse_args(argv)

    root = Path(__file__).resolve().parents[2]
    if args.check_models and args.mode != "gmail":
        ap.error("--check-models can dung cung --mode gmail.")
    settings = Settings(db_path=root / args.db, clock_mode="system",
                        email_backend=args.mode, environment="simulation",
                        **(_GMAIL_MODELS if args.mode == "gmail" else {}))
    if args.mode == "gmail":
        try:
            _check_gmail_models(settings)
        except RuntimeError as exc:
            ap.error(str(exc))
        print(f"[models] Jev Multi-Intent=on | Jev Score=on | Qwen={settings.llm_model}")
        if args.check_models:
            return 0
    settings.ensure_runtime_dir()
    if getattr(args, "no_seed", False) is False:
        from ..seed import seed
        from ..seed_hosting import seed_hosting
        store0 = SQLiteStore(settings.db_path, get_clock(settings))
        store0.migrate()
        seed(store0, now=store0.clock.now())
        seed_hosting(store0, now=store0.clock.now())
        store0.close()

    # Mock demo: gửi email từ 1 khách --register (1 web -> luồng restart
    # rõ ràng). Không --register -> dùng khách seed minhanh@example.vn.
    if args.mode == "mock":
        if args.register:
            email = args.register[0].split(":")[0].strip()
            sample = [EmailMessage("mock-1", email,
                                   "Website đang không chạy, "
                                   "vui lòng khởi động lại.",
                                   subject="[Khách hàng] website sự cố")]
        else:
            sample = _mock_inbox_seed()
    else:
        sample = []
    inbox = _make_inbox(args.mode, sample)
    agent = OrchestrationAgent(settings, inbox,
                               skills_dir=Path("data/skills"),
                               register=args.register or None)

    if args.once:
        out = agent.tick()
        print(f"[agent] 1 tick: {out}")
        agent.stop()
        return 0
    agent.run(poll_seconds=args.poll,
              max_ticks=args.limit_ticks)
    return 0


def _mock_inbox_seed() -> List[EmailMessage]:
    """Mau inbox mock de 'chung minh toan van khép' khi chay --mode mock
    ma KHONG --register (0 mang, 0 token). Sender phai nam trong seed
    (minhanh@example.vn) de pipeline resolve customer + co so that tu DB."""
    return [
        EmailMessage("mock-1", "minhanh@example.vn",
                     "Website shop-minh.vn dang khong chay, "
                     "vui long khoi dong lai.",
                     subject="[Khach hang] shop-minh.vn su co"),
    ]


if __name__ == "__main__":
    import sys
    raise SystemExit(main(sys.argv[1:]))
