"""
P5 - MailProcessor: nối inbox (mock/gmail) -> P3 multi-intent -> engine
-> P4 draft (grounded). 1 nơi duy nhất xử lý 1 email, trả record có kiểu.

NGUYÊN TẮC:
- DEDUP IDEMPOTENT: msg_id đã có case (inbox.case_for) -> trả case cũ,
  KHÔNG chạy lại engine (1 email = 1 case, tái gửi email không nhân đôi
  đơn/receipt).
- KHÔNG ĐOÁN KHÁCH: email người gửi không có trong bảng customers ->
  status='unknown_sender', KHÔNG tạo case, KHÔNG bịa customer_id
  (SOP v2 bước 1: thiếu định danh -> chờ, không suy diễn).
- JEV DECISION (arm, chỉ khi bật): intent của email do RULES P0+P3 quyết
  (deterministic mainline). Khi bật arm + Jev chạy được, lấy
  classify_intent của Jev để ghi `jev_label`/`jev_agreement` (đối chiếu),
  NHƯNG quyết định cuối vẫn theo rules (kiến trúc "LLM đọc, rules quyết"
  - Jev là decision arm, không phải người phán quyết). Jev lỗi -> ghi
  jev_reason, không bịa (mục 4 PROJECT_STATE).
- Trả `ProcessRecord` (case_id, state, draft email, goals, jev) - audit
  được, trace được (msg_id -> case_id qua inbox).
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import math
import re
from typing import Any, Dict, Optional

from ..business.hosting import HostingService
from ..models.v2 import CaseState, ExtractedGoal, InboundMessage, IntentGroup
from ..storage.sqlite_store import SQLiteStore, new_id
from ..workflows.engine import OrchestrationEngine
from .decisions import JevArm
from .inbox import EmailMessage, Inbox
from .intent_router import has_out_of_scope_signal
from .email_entities import (
    extract_entities, mentioned_plan_ids, resolve_owned_instance, restore_selection, unquoted_body,
)
from .email_skills import compose_email, load_skills, plan_email_response
from .jev_multi import INTENT_ORDER, JevMultiArm
from .knowledge_routing import routing_candidates, route_from_ranking
from .multi_intent import (
    classify_segments, explicit_price_inquiry, merge_goals, separate_order_request,
    site_check_evidence, catalog_inquiry, website_operation,
)
from .outbox_dispatcher import OutboxDispatcher
from pathlib import Path


_INTENT_CLARIFICATIONS = {
    "order_purchase": "Nếu Quý khách cần tư vấn gói hosting, vui lòng cho biết tên gói và Quý khách muốn hỏi giá hay đăng ký.",
    "tech_support": "Nếu Quý khách cần hỗ trợ kỹ thuật thêm, vui lòng cho biết tên miền và việc cần hỗ trợ.",
    "out_of_scope": "Nếu Quý khách có yêu cầu khác ngoài phần hosting, vui lòng mô tả rõ nội dung cần hỗ trợ.",
}


def _is_automated_sender(sender: str) -> bool:
    """Bỏ qua thư hệ thống tự động, không biến thành yêu cầu hosting."""
    low = (sender or "").strip().lower()
    local, _, domain = low.partition("@")
    return (domain in {"google.com", "googleusercontent.com"}
            and ("noreply" in local or "no-reply" in local))


@dataclass
class ProcessRecord:
    msg_id: str
    case_id: Optional[str]
    status: str                     # includes model_deferred for a retryable intake failure
    email: str = ""
    state: str = ""
    grounded: bool = True
    goals: int = 0
    jev: Optional[Dict[str, Any]] = None   # {label, agreement, reason}
    outbox_id: Optional[str] = None         # id outbox đã ghi draft
    retrieval_trace: dict = field(default_factory=dict)

    def as_record(self) -> Dict[str, Any]:
        return {k: v for k, v in self.__dict__.items()}


class MailProcessor:
    def __init__(self, store: SQLiteStore, engine: OrchestrationEngine,
                 inbox: Inbox, jev: Optional[JevArm] = None,
                 jev_enabled: bool = False,
                 skills_dir: Path = Path("data/skills"),
                 kb_retriever=None, settings=None, *, jev_multi: Optional[JevMultiArm] = None):
        self.store = store
        self.engine = engine
        self.inbox = inbox
        self.jev = jev
        self.jev_enabled = jev_enabled
        self.jev_multi = jev_multi
        self.settings = settings or getattr(engine, "settings", None)
        self.require_jev_routing = getattr(self.settings, "require_jev_routing", False)
        self.draft_mode = str(getattr(self.settings, "draft_mode", "template")).lower()
        self.draft_llm = None
        self.draft_provider_reason = "template_configured"
        if self.draft_mode == "llm":
            try:
                from .providers import make_provider
                self.draft_llm = make_provider(self.settings)
                self.draft_provider_reason = "provider_ready"
            except Exception as exc:
                self.draft_provider_reason = f"provider_unavailable:{type(exc).__name__}"
        elif self.draft_mode != "template":
            self.draft_mode = "template"
            self.draft_provider_reason = "invalid_draft_mode"
        self.kb_retriever = kb_retriever
        self._embedding_details = {"provider": "custom"} if kb_retriever is not None else {}
        self._retrieval_trace = []
        self.skills = load_skills(skills_dir)
        if self.kb_retriever is None and self.settings is not None:
            self.kb_retriever = self._build_kb_retriever()

    def _build_kb_retriever(self):
        """Construct the configured KB2 retriever without making network calls."""
        from ..kb2 import KBRetrieverV2

        index_path = Path(self.settings.kb_dir) / "index.json"
        if not index_path.exists():
            return None
        mode = str(getattr(self.settings, "reranker_mode", "weighted"))
        reranker = self.jev if mode == "jev" else None
        embedding_options = {}
        self._embedding_details = {"provider": "hash", "model": "hash_embedding"}
        if str(getattr(self.settings, "embedding_provider", "hash")).lower() == "ollama":
            from .embedding_service import EmbeddingService
            embedder = EmbeddingService(
                model=getattr(self.settings, "embedding_model", "nomic-embed-text"),
                base_url=getattr(self.settings, "llm_base_url", "http://localhost:11434"),
            )
            embedding_options = {"embed_fn": embedder.embed_query,
                                 "embed_documents": embedder.embed_documents}
            self._embedding_details = {"provider": "ollama", "model": embedder.model}
        return KBRetrieverV2(
            index_path,
            top_k=getattr(self.settings, "retrieval_final_sections", 5),
            pool_k=getattr(self.settings, "retrieval_rerank_pool", 10),
            rrf_k=getattr(self.settings, "retrieval_rrf_k", 60),
            reranker=reranker,
            reranker_mode=mode,
            expand=True,
            **embedding_options,
        )

    @staticmethod
    def _goal_query(goal, body: str) -> str:
        parts = [str(goal.intent.value), str(goal.requested_action or "")]
        parts.extend(f"{key} {value}" for key, value in
                     sorted((goal.entities or {}).items()) if value is not None)
        return " ".join(part for part in parts if part).strip() or body[:500]

    def _retrieve_for_goals(self, goals, body: str, *, select_route: bool = False) -> list:
        """Find SOP evidence for each goal; customer facts remain SQL-only."""
        self._retrieval_trace = []
        if self.kb_retriever is None:
            self._retrieval_trace.append({
                "status": "unavailable", "reason": "kb_index_unavailable",
                "rerank": {"actual_arm": "none", "fallback_reason": "kb_index_unavailable"}})
            return []

        hits = []
        for goal in goals:
            query = self._goal_query(goal, body)
            candidates = routing_candidates(goal) if self.require_jev_routing else None
            if candidates is not None:
                query = f"{query} {candidates[0]}"
            try:
                rows = (self.kb_retriever.search(query, candidate_ids=set(candidates[1]))
                        if candidates is not None else self.kb_retriever.search(query))
            except Exception as exc:
                self._retrieval_trace.append({
                    "goal_id": goal.goal_id, "query": query,
                    "embedding": self._embedding_details,
                    "status": "error", "reason": type(exc).__name__})
                continue
            hit_records = []
            for row in rows:
                record = row.as_record()
                record["goal_id"] = goal.goal_id
                record["query"] = query
                hit_records.append(record)
                hits.append(row)
            rerank = self._kb_rerank_trace()
            routing = None
            if candidates is not None and rerank.get("actual_arm") == "jev":
                routing = route_from_ranking(goal, candidates[1], rows, apply=select_route)
            self._retrieval_trace.append({
                "goal_id": goal.goal_id, "query": query,
                "status": "retrieved", "hits": hit_records,
                "embedding": self._embedding_details,
                "rerank": rerank,
                "routing": routing,
                "fallback_reasons": sorted({h.jev_reason for h in rows
                                             if h.jev_reason}),
            })
        return hits

    def _routing_deferred(self, msg, goals, review) -> Optional[ProcessRecord]:
        if not self.require_jev_routing:
            return None
        if not review.get("available") or review.get("branch_failures"):
            component = "jev_multi_intent"
        else:
            evidence = {row.get("goal_id"): row for row in self._retrieval_trace}
            actionable = (goal for goal in goals if goal.intent in
                          (IntentGroup.TECH_SUPPORT, IntentGroup.ORDER_PURCHASE))
            for goal in actionable:
                result = evidence.get(goal.goal_id, {})
                if (result.get("rerank", {}).get("actual_arm") != "jev"
                        or (routing_candidates(goal) is not None and not result.get("routing"))):
                    component = "jev_score"
                    break
            else:
                return None
        return ProcessRecord(msg_id=msg.msg_id, case_id=None, status="model_deferred",
                             grounded=False, retrieval_trace={
                                 "failed_component": component, "intent_multi": review,
                                 "retrieval": self._retrieval_trace,
                             })

    def _persist_trace(self, case_id: str, msg_id: str, trace: dict) -> None:
        """Persist safe trace; never store credentials or provider payloads."""
        now = (self.store.clock.now().isoformat() if self.store.clock else
               __import__("datetime").datetime.now().isoformat())
        self.store.connect().execute(
            "INSERT OR REPLACE INTO processing_traces "
            "(trace_id, case_id, inbound_msg_id, trace_json, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (f"trace_{msg_id}", case_id, msg_id,
             json.dumps(trace, ensure_ascii=False, allow_nan=False), now))

    def persist_case_trace(self, case_id: str, trace: dict, *, key: str = "jev_kb_trace") -> None:
        conn = self.store.connect()
        row = conn.execute("SELECT metadata FROM cases WHERE case_id = ?",
                           (case_id,)).fetchone()
        if not row:
            return
        metadata = json.loads(row["metadata"] or "{}")
        metadata[key] = trace
        conn.execute("UPDATE cases SET metadata = ? WHERE case_id = ?",
                     (json.dumps(metadata, ensure_ascii=False, allow_nan=False), case_id))

    def _kb_rerank_trace(self) -> dict:
        state = getattr(self.kb_retriever, "_last_rerank", {})
        return {key: state.get(key) for key in
                ("actual_arm", "model", "latency_ms", "fallback_reason")}

    def get_case_trace(self, case_id: str) -> dict:
        """Read persisted E2E trace for ops/demo inspection."""
        row = self.store.connect().execute(
            "SELECT trace_json FROM processing_traces WHERE case_id = ? "
            "ORDER BY created_at DESC LIMIT 1", (case_id,)).fetchone()
        return json.loads(row["trace_json"]) if row else {}

    @staticmethod
    def _trace_decision(decision) -> dict:
        return {
            "available": bool(decision.available),
            "model": decision.model,
            "latency_ms": decision.latency_ms,
            "request_id": None,
            "reason": decision.reason or decision.typed_error or "",
        }

    def _ground_with_jev(self, draft, hits) -> list:
        if not self.jev_enabled or self.jev is None:
            return []
        evidence = "\\n".join(hit.text for hit in hits)[:12000]
        checks = []
        for section in draft.sections:
            for sentence in section.sentences:
                if not sentence.fact_id or not sentence.text.strip():
                    continue
                try:
                    dec = self.jev.ground_claim(sentence.text, evidence,
                                                request_id=f"mail-ground-{draft.case_id}")
                    valid = (dec.available and dec.value is not None
                             and math.isfinite(dec.value))
                    checks.append({
                        "fact_id": sentence.fact_id,
                        "available": bool(dec.available),
                        "score": dec.value if valid else None,
                        "model": dec.model,
                        "latency_ms": dec.latency_ms,
                        "reason": dec.reason or dec.typed_error or "",
                        "result": "supported" if valid and dec.value >= 0.7
                                 else "not_confirmed",
                    })
                except Exception as exc:
                    checks.append({"fact_id": sentence.fact_id,
                                   "available": False,
                                   "score": None,
                                   "reason": type(exc).__name__,
                                   "result": "not_confirmed"})
        return checks

    def draft_arm_trace(self, draft) -> dict:
        sources = [s.draft_source for s in draft.sections]
        actual = "llm" if any(s == "llm" for s in sources) else "template"
        if any(s == "fallback_from_llm" for s in sources):
            actual = "template"
        reasons = []
        for section in draft.sections:
            if section.draft_source == "fallback_from_llm":
                rej = getattr(section, "llm_reject", None)
                if rej is not None:
                    reasons.extend(rej.violations)
                if not rej:
                    reasons.extend(section.grounding.violations)
        return {
            "requested_mode": self.draft_mode,
            "actual_arm": actual,
            "sections": sources,
            "provider": getattr(self.draft_llm, "name", ""),
            "model": getattr(self.draft_llm, "model", ""),
            "provider_reason": self.draft_provider_reason,
            "fallback_reasons": reasons,
        }

    def _intent_advisory(self, goals, text: str) -> dict:
        if not self.jev_enabled or self.jev is None:
            return {"used": False, "reason": "jev_disabled_or_missing"}
        decision = self.jev.classify_intent(text, request_id="mail-processor")
        gated = JevArm.gated_label(decision)
        return {
            **self._trace_decision(decision),
            "used": gated is not None,
            "label": gated,
            "rules_goals": [g.intent.value for g in goals],
            "advisory_agrees": (gated in [g.intent.value for g in goals]
                                if gated else None),
        }

    def _review_intents(self, goals, text: str, body: str) -> tuple[dict, Optional[ExtractedGoal]]:
        rule_intents = list(dict.fromkeys(goal.intent.value for goal in goals))
        trace = {"available": False, "rules_intents": rule_intents, "model_intents": [],
                 "extra_intents": [], "needs_confirmation": [], "added_goals": []}
        if not self.jev_enabled or self.jev_multi is None:
            return {**trace, "reason": "jev_multi_disabled"}, None
        try:
            decision = self.jev_multi.branch_ab(text, request_id="gmail-intent-review")
        except Exception as exc:
            return {**trace, "reason": type(exc).__name__}, None
        trace.update(available=decision.available, reason=decision.reason, branch=decision.branch,
                     requests=decision.requests, latency_ms=decision.latency_ms,
                     branch_failures=decision.branch_failures)
        if not decision.available:
            return trace, None

        model_intents = [name for name in INTENT_ORDER if name in decision.intents]
        extra = [name for name in model_intents if name not in rule_intents]
        trace.update(model_intents=model_intents, extra_intents=extra,
                     needs_confirmation=list(extra))
        if "out_of_scope" in extra and not has_out_of_scope_signal(text):
            trace["needs_confirmation"].remove("out_of_scope")
            trace["ignored_intents"] = ["out_of_scope"]
        if "order_purchase" not in extra:
            return trace, None

        if "out_of_scope" in rule_intents:
            body = separate_order_request(body)
            if not body:
                trace["needs_confirmation"].remove("order_purchase")
                trace.setdefault("ignored_intents", []).append("order_purchase")
                return trace, None

        evidence = explicit_price_inquiry(body)
        catalog = next((part for part in body.splitlines() if catalog_inquiry(part)
                        and not website_operation(part)), None)
        if evidence is None and catalog is None:
            return trace, None
        plan_id, excerpt = evidence or (None, catalog)
        if plan_id and HostingService(self.store).lookup_plan(plan_id) is None:
            return trace, None
        goal = ExtractedGoal(goal_id=new_id("g"), intent=IntentGroup.ORDER_PURCHASE,
                             requested_action="inquiry",
                             entities={"plan_id": plan_id, "source_texts": [excerpt]})
        trace["needs_confirmation"].remove("order_purchase")
        trace["added_goals"].append({"goal_id": goal.goal_id, "intent": goal.intent.value,
                                     "action": goal.requested_action, "plan_id": plan_id})
        return trace, goal

    def _site_check_goal(self, body: str, customer_id: str, review: dict) -> Optional[ExtractedGoal]:
        evidence = site_check_evidence(body)
        if evidence is None:
            return None
        domain, explicit = evidence
        suggestions = review["needs_confirmation"]
        jev_support = ("tech_support" in suggestions and not review.get("branch_failures"))
        if not explicit and not jev_support:
            return None

        if not domain:
            if "tech_support" not in suggestions:
                suggestions.append("tech_support")
            return None

        instance_id = resolve_owned_instance(self.store, domain, customer_id)
        target = {"instance_id": instance_id} if instance_id else {"unmatched_domains": [domain]}
        goal = ExtractedGoal(
            goal_id=new_id("g"), intent=IntentGroup.TECH_SUPPORT, requested_action="site_check",
            entities={**target, "customer_id": customer_id,
                      "requested_operation": "site_check", "source_texts": [body]},
        )
        if "tech_support" in suggestions:
            suggestions.remove("tech_support")
        review["added_goals"].append({
            "goal_id": goal.goal_id, "intent": goal.intent.value, "action": goal.requested_action,
            **target, "source": "rules" if explicit else "jev_multi",
        })
        return goal

    # ---------------------------------------------------- resolve khách
    def _resolve_customer(self, sender_email: str) -> Optional[str]:
        """Tra bảng customers theo email người gửi. Không có -> None
        (KHÔNG đoán customer, SOP v2 bước 1)."""
        row = self.store.connect().execute(
            "SELECT customer_id FROM customers WHERE lower(email)=?",
            (sender_email.strip().lower(),)).fetchone()
        return row[0] if row else None

    # ---------------------------------------------- (17/11) khach moi
    def _auto_register_customer(self, sender_email: str) -> str:
        """Tao tai khoan khach moi theo email nguoi gui (idempotent).

        Chi goi khi intent = MUA (order_purchase): dich vu that cho phep
        khach chua co trong CSDL tu tao tai khoan -> luong mua binh thuong.
        Khong tao hosting/instance (khong biai) - chi customer.
        Mat khau cap RIENG sau thanh toan (CredentialService, trong
        site.issue) - tai diem nay tai khoan chua co quyen gi.
        """
        import hashlib
        conn = self.store.connect()
        low = sender_email.strip().lower()
        h = int(hashlib.sha256(low.encode()).hexdigest(), 16)
        cid = f"KH-NEW-{h % 9000 + 1000:04d}"
        now_iso = self.store.clock.now().isoformat() if self.store.clock \
            else __import__("datetime").datetime.now().isoformat()
        conn.execute(
            "INSERT OR IGNORE INTO customers (customer_id, name, email, phone,"
            " created_at) VALUES (?,?,?,?,?)",
            (cid, f"Khach moi ({low})", low, None, now_iso))
        print(f"  [register] khach moi {low} -> {cid} (tu dong, "
              f"mat khau se cap sau thanh toan)")
        return cid

    def _handle_new_customer_support(self, msg: EmailMessage, probe) -> ProcessRecord:
        """Khach moi HOIDUOC KY THUAT (chua co tai khoan/website nao).

        Khong biai instance: tao case + escalation 'KHONG_TAI_KHOAN', gui
        email huong dan (dung email da dang ky hoac mua goi moi).
        Status='new_customer_support' (khac unknown_sender cu: co case +
        co email tra, co trace) - idempotent (mark_processed voi case).
        """
        case_id = new_id("case")
        # Khong tao tai khoan cho yeu cau HOI DUOC (chưa co dich vu de ho tro).
        # Tai khoan chi duoc tao khi KHACH MUA (order_purchase) -> cap quyen.
        self.store.create_case(case_id, msg.sender, customer_id=None)
        self.store.create_escalation(
            new_id("esc"), case_id, "NO_ACCOUNT",
            "khach moi (chua co tai khoan) yeu cau ho tro ky thuat - "
            "khong biai instance",
            trace_refs=[], next_step=("khach dung email da dang ky "
                                       "hoac gui email 'muon mua goi' de tao tai khoan"))
        # email huong dan (khong fact - U toan bo, khong bia so)
        email = (
            "Xin chao qui khach,\n\n"
            "Chung toi nhan duoc yeu cau ho tro ky thuat cua ban. Tuy nhien, "
            "email {em} cua ban CHUA co tai khoan khach hang trong he thong "
            "cua chung toi, nen khong co thong tin ve website/dich vu de "
            "xu ly.\n\n"
            "Qui khach vui long:\n"
            "1. Neu da dang ky truoc do: gui yeu cau lai tu email DA DANG KY.\n"
            "2. Neu muon dung dich vu: gui email 'Toi muon mua goi ' (vi du "
            "Hosting Pro) - he thong se tu dong tao tai khoan va tao don "
            "thanh toan cho ban.\n\n"
            "Tran chung,"
            "Doi ho tro ky thuat (email do he thong soan theo quy trinh)."
            .format(em=msg.sender))
        outbox_id = new_id("out")
        ohash = OutboxDispatcher.outcome_hash(case_id, 0, "new_customer", email)
        # (19/11) Subject KHONG lo id case (case_id la noi bo, khong de khach
        # thay) va KHONG chua "Tra loi" (de filter anti-spam thuc ten
        # 'Tra loi [An Phu]' va he thong khong bi trun).
        self.store.enqueue_outbox(outbox_id, case_id, msg.sender,
                                  "Tra loi hoi cho: tai khoan chua co", email,
                                  "new_customer", ohash,
                                  inbound_msg_id=msg.msg_id)
        self.inbox.mark_processed(msg.msg_id, case_id)
        return ProcessRecord(msg_id=msg.msg_id, case_id=case_id,
                            status="new_customer_support", email=email,
                            grounded=False, outbox_id=outbox_id)

    def _remember_message(self, msg: EmailMessage, case_id: str, body: str) -> None:
        provider = self.engine.settings.email_backend
        sender = msg.sender.strip().lower()
        self.store.insert_message(InboundMessage(
            message_id=new_id("msg"), provider=provider, external_message_id=msg.msg_id,
            external_thread_id=msg.thread_id, in_reply_to=msg.in_reply_to,
            sender=sender, subject=msg.subject, raw_body=msg.body, normalized_body=body,
            received_at=self.engine.clock.now(), content_hash=hashlib.sha256(body.encode()).hexdigest(),
        ))
        row = self.store.find_message_by_external(provider, sender, msg.msg_id)
        if row:
            self.store.link_case_message(case_id, row["message_id"])

    def _reply_case(self, msg: EmailMessage, customer_id: str) -> Optional[str]:
        if not msg.in_reply_to:
            return None
        conn = self.store.connect()
        sender = msg.sender.strip().lower()
        outgoing = re.fullmatch(r"\s*<([^<>@]+)@totnghiep\.local>\s*", msg.in_reply_to)
        if outgoing:
            rows = conn.execute(
                "SELECT DISTINCT c.case_id FROM outbox o JOIN cases c USING(case_id)"
                " WHERE o.outbox_id=? AND o.status='sent' AND lower(c.sender)=? AND c.customer_id=?",
                (outgoing[1], sender, customer_id),
            ).fetchall()
            return rows[0][0] if len(rows) == 1 else None

        rows = conn.execute(
            "SELECT DISTINCT c.case_id FROM messages m JOIN case_messages cm USING(message_id)"
            " JOIN cases c USING(case_id) WHERE m.provider=? AND m.external_message_id=?"
            " AND m.sender=? AND c.customer_id=?",
            (self.engine.settings.email_backend, msg.in_reply_to, sender, customer_id),
        ).fetchall()
        if rows:
            return rows[0][0] if len(rows) == 1 else None
        if not msg.thread_id:
            return None
        rows = conn.execute(
            "SELECT DISTINCT c.case_id FROM outbox o JOIN cases c USING(case_id)"
            " WHERE o.gmail_thread_id=? AND o.status='sent' AND lower(c.sender)=? AND c.customer_id=?",
            (msg.thread_id, sender, customer_id),
        ).fetchall()
        return rows[0][0] if len(rows) == 1 else None

    def _resume_reply(self, msg: EmailMessage, case_id: str, customer_id: str, body: str) -> Optional[ProcessRecord]:
        rows = self.store.get_goals(case_id)
        goals = [ExtractedGoal(
            goal_id=row["goal_id"], intent=IntentGroup(row["intent"]),
            requested_action=row["requested_action"], entities=json.loads(row["entities"]),
        ) for row in rows]
        waits = [t for t in self.store.get_tasks(case_id)
                 if t["state"] == "waiting" and t["wait_reason"] == "customer_info"
                 and t["handler"] in ("hosting.site.check", "hosting.backup.select")]
        if len(waits) != 1:
            return None
        wait = waits[0]
        goal = next(g for g in goals if g.goal_id == wait["goal_id"])
        if wait["handler"] == "hosting.site.check":
            text = body
            suggested = goal.entities.get("suggested_domain")
            if suggested and body.strip().lower().rstrip(".!") in ("đúng", "đúng rồi", "vâng", "xác nhận"):
                text = suggested
            entities = extract_entities(text, self.store, customer_id)["tech_support"]
            if not entities.keys() & {"instance_id", "unmatched_domains", "ambiguous_domains"}:
                entities = {}
            else:
                entities["suggested_domain"] = entities.get("suggested_domain", "")
                for key in ("unmatched_domains", "ambiguous_domains"):
                    entities.setdefault(key, [])
                if goal.entities.get("requested_operation") == "restore":
                    entities["restore_domains"] = restore_selection(text).get("restore_domains", [])
        else:
            selection = restore_selection(body)
            keys = ("backup_id", "backup_before", "backup_date", "backup_latest", "backup_before_last_restore")
            entities = {key: selection.get(key, "") for key in keys}
            entities["backup_selection_ambiguous"] = bool(selection.get("backup_selection_ambiguous"))
            entities["backup_reference_invalid"] = not any(entities.values())
        if entities:
            goal.entities.update(entities)
        review, _ = self._review_intents(goals, body, body)
        deferred = self._routing_deferred(msg, [], review)
        if deferred:
            return deferred
        hits = self._retrieve_for_goals(goals, body)
        deferred = self._routing_deferred(msg, goals, review)
        if deferred:
            return deferred
        if entities:
            self.engine.resume_with_customer_info(case_id, goal.goal_id, entities)
            self.engine.run_due(case_id)
        intent_trace = self._intent_advisory(goals, body)
        return self._respond_to_case(msg, case_id, goals, body, review, [], hits, intent_trace)

    def process_one(self, msg: EmailMessage) -> ProcessRecord:
        # 1) DEDUP idempotent
        existing = self.inbox.case_for(msg.msg_id)
        if not existing:
            stored = self.store.find_message_by_external(
                self.engine.settings.email_backend, msg.sender.strip().lower(), msg.msg_id)
            if stored:
                link = self.store.connect().execute(
                    "SELECT case_id FROM case_messages WHERE message_id=?", (stored["message_id"],)
                ).fetchone()
                existing = link[0] if link else None
        if existing == "__unknown__":
            # (16/11) email unknown_sender đã duoc 'da xu ly' -> skip an toan.
            return ProcessRecord(msg_id=msg.msg_id, case_id=None,
                                 status="unknown_sender", grounded=False)
        if existing:
            view = self.store.build_case_view(existing)
            return ProcessRecord(
                msg_id=msg.msg_id, case_id=existing, status="dedup",
                email="", state=(view.processing_state.value if view else ""),
                goals=(len(view.goal_outcomes) if view else 0))

        # (27/11) Lọc thư hệ thống TỰ ĐỘNG (noreply/noreply-accounts@...,
        # CloudPlatform-noreply@google.com...): không phải khách hosting ->
        # KHÔNG tạo case, KHÔNG auto-register, KHÔNG gửi "tra loi" (đúng
        # nguyên tắc unknown_sender). Gắn nhãn '__unknown__' ben vung qua
        # inbox (giao dien Inbox chuẩn) de email nay khong bao giu duoc
        # handle lai.
        if _is_automated_sender(msg.sender):
            self.inbox.mark_processed(msg.msg_id, "__unknown__")
            return ProcessRecord(msg_id=msg.msg_id, case_id=None,
                                status="unknown_sender", grounded=False)

        # 2) resolve khách (không đoán)
        self._retrieval_trace = []
        cust = self._resolve_customer(msg.sender)
        current_body = unquoted_body(msg.body)
        if cust:
            case_id = self._reply_case(msg, cust)
            if case_id:
                resumed = self._resume_reply(msg, case_id, cust, current_body)
                if resumed:
                    return resumed
        # Keep a verified, line-wrapped price question together for segmentation.
        if "\n" in current_body:
            price_evidence = explicit_price_inquiry(current_body)
            if price_evidence:
                _, price_excerpt = price_evidence
                current_body = current_body.replace(price_excerpt, " ".join(price_excerpt.split()), 1)
        subject_signal = "" if msg.in_reply_to or re.match(r"^\s*re\s*:", msg.subject, re.I) else msg.subject
        current_text = "\n".join(filter(None, (subject_signal, current_body)))
        res = classify_segments(current_text)
        goals = [goal for goal in merge_goals(res.segments, new_id)
                 if goal.intent is not IntentGroup.UNKNOWN]
        review, quote_goal = self._review_intents(goals, current_text, current_body)
        deferred = self._routing_deferred(msg, [], review)
        if deferred:
            return deferred
        if cust is None and quote_goal is None and not any(
                goal.intent is IntentGroup.ORDER_PURCHASE for goal in goals):
            return self._handle_new_customer_support(msg, goals)
        check_goal = None
        if cust is not None and not goals and quote_goal is None:
            check_goal = self._site_check_goal(current_text, cust, review)
        questions = [_INTENT_CLARIFICATIONS[name] for name in review["needs_confirmation"]]
        if not goals and quote_goal is None and check_goal is None:
            # OOT (khong biet intent / khong co muc tieu): van TA case (trace)
            # + ghi draft OOT vao OUTBOX -> khach nhan mail lich su
            # "vui long mo ta ro them" (P4: khong doan, xin thong tin).
            # Chong gui trung lan chay lai: UNIQUE(case,kind,hash) + guard
            # 'da co sent cung noi dung' trong OutboxDispatcher.
            case_id = new_id("case")
            self.store.create_case(case_id, msg.sender, customer_id=cust)
            if questions:
                self.store.update_case(case_id, processing_state="waiting")
                reply = compose_email([], [], clarification=questions)
                trace = {"intent_multi": review}
                self._persist_trace(case_id, msg.msg_id, trace)
                self.persist_case_trace(case_id, trace)
                outbox_id = new_id("out")
                ohash = OutboxDispatcher.outcome_hash(case_id, 0, "reply", reply)
                self.store.enqueue_outbox(outbox_id, case_id, msg.sender,
                                          "Lam ro yeu cau ho tro", reply, "reply", ohash,
                                          inbound_msg_id=msg.msg_id)
                self.inbox.mark_processed(msg.msg_id, case_id)
                return ProcessRecord(msg_id=msg.msg_id, case_id=case_id, status="needs_clarification",
                                     state="waiting", email=reply, outbox_id=outbox_id,
                                     retrieval_trace=trace)
            # OOT vẫn là một orchestration outcome: tạo escalation có kiểu và
            # trace để không biến "chuyển bộ phận" thành câu chữ không có record.
            self.store.create_escalation(
                new_id("esc"), case_id, "OUT_OF_SCOPE",
                "không có goal thuộc phạm vi hosting tự động",
                trace_refs=[], next_step="nhân viên tiếp nhận và định tuyến thủ công")
            oot_email = self._draft_oot_only()
            outbox_id = new_id("out")
            ohash = OutboxDispatcher.outcome_hash(case_id, 0, "oot", oot_email)
            # (19/11) Subject khong lo id case noi bo (khong thay).
            self.store.enqueue_outbox(outbox_id, case_id, msg.sender,
                                      "Tra loi hoi cho: ngoai pham vi xu ly",
                                      oot_email, "oot", ohash,
                                      inbound_msg_id=msg.msg_id)
            trace = {"intent_multi": review}
            self._persist_trace(case_id, msg.msg_id, trace)
            self.persist_case_trace(case_id, trace)
            self.inbox.mark_processed(msg.msg_id, case_id)
            return ProcessRecord(msg_id=msg.msg_id, case_id=case_id,
                                 status="no_goal", email=oot_email,
                                 outbox_id=outbox_id)
        for goal in goals:
            segment = "\n".join(goal.entities["source_texts"])
            if goal.intent is IntentGroup.TECH_SUPPORT:
                entities = extract_entities(segment, self.store, cust).get("tech_support", {})
                if len(goals) == 1 and not any(k in entities for k in
                                               ("instance_id", "unmatched_domains", "ambiguous_domains")):
                    entities = extract_entities(current_body, self.store, cust,
                                                subject=subject_signal).get("tech_support", {})
                if quote_goal is not None:
                    excerpt = quote_goal.entities["source_texts"][0]
                    plans = mentioned_plan_ids(segment.replace(excerpt, ""))
                    entities.pop("plan_id", None)
                    if plans:
                        entities["plan_id"] = plans[0]
                goal.entities.update(entities)
                operation = goal.entities.get("requested_operation") or website_operation(segment)
                if not operation and len(goals) == 1 and website_operation(current_body) == "site_check":
                    operation = "site_check"
                if operation:
                    goal.entities["requested_operation"] = operation
                if operation == "site_check":
                    goal.requested_action = "site_check"
                if goal.requested_action == "site_check" and entities.get("instance_id"):
                    review["added_goals"].append({
                        "goal_id": goal.goal_id, "intent": "tech_support", "action": "site_check",
                        "instance_id": entities["instance_id"], "source": "rules",
                    })
                if operation == "restore":
                    supplements = [s.text for s in res.segments if s.intent is IntentGroup.UNKNOWN]
                    if sum(g.entities.get("requested_operation") == "restore" for g in goals) == 1:
                        segment = "\n".join([segment, *supplements])
                    goal.entities.update(restore_selection(segment))
                if goal.entities.get("plan_id") and not operation:
                    goal.conditions.append("diagnosis_is=QUOTA_EXCEEDED")
            elif goal.intent is IntentGroup.ORDER_PURCHASE:
                plans = mentioned_plan_ids(segment)
                if plans and not catalog_inquiry(segment):
                    goal.entities["plan_id"] = plans[0]
        if quote_goal is not None:
            goals.append(quote_goal)
        if check_goal is not None:
            goals.append(check_goal)

        # 4) Rank compatible SOP evidence before handing goals to the Compiler.
        kb_hits = self._retrieve_for_goals(goals, current_body, select_route=True)
        deferred = self._routing_deferred(msg, goals, review)
        if deferred:
            return deferred
        if cust is None:
            cust = self._auto_register_customer(msg.sender)
            for goal in goals:
                if goal.intent is IntentGroup.TECH_SUPPORT:
                    segment = "\n".join(goal.entities["source_texts"])
                    goal.entities.update(extract_entities(segment, self.store, cust)["tech_support"])
        intent_trace = self._intent_advisory(goals, current_text)

        # 5) engine (compile + run due)
        case_id = new_id("case")
        self.store.create_case(case_id, msg.sender, customer_id=cust)
        self.engine.compile_and_store(case_id, goals)
        self.engine.run_due(case_id)
        return self._respond_to_case(msg, case_id, goals, current_body, review, questions, kb_hits, intent_trace)

    def _respond_to_case(self, msg, case_id, goals, body, review, questions, kb_hits, intent_trace):
        view = self.store.build_case_view(case_id)

        # 6) P4: draft + deterministic grounding (fact pool từ receipts/DB).
        #    Arm LLM (DATN_DRAFT_MODE=llm + provider) là TUỲ CHỌN: lỗi/vi phạm
        #    grounding -> template tất định. Trace ghi actual draft arm + lý do.
        combined_result = (view.processing_state is CaseState.PARTIAL or
                           (view.processing_state is CaseState.COMPLETED
                            and (len(goals) > 1 or bool(questions))))
        draft = plan_email_response(case_id, goals, view, view.business_results,
                                    self.skills, llm=self.draft_llm,
                                    draft_mode=self.draft_mode, clarification=questions,
                                    email_kind="result" if combined_result else "reply")
        jev_checks = self._ground_with_jev(draft, kb_hits)
        draft_trace = self.draft_arm_trace(draft)
        immediate_result = (combined_result or
                            (view.processing_state is CaseState.COMPLETED
                             and len(draft.sections) == 1
                             and draft.sections[0].skill in ("support_active", "support_check")))
        notification_kind = "result" if immediate_result else "reply"
        trace = {"intent_advisory": intent_trace,
                 "intent_multi": review,
                 "retrieval": self._retrieval_trace,
                 "grounding_checks": jev_checks,
                 "draft": draft_trace,
                 "notification_kind": notification_kind}
        self._persist_trace(case_id, msg.msg_id, trace)
        self._retrieval_trace = trace

        # 5a) V2: goal bị REJECTED (ngoài phạm vi) cũng phải có escalation
        #     record (không chỉ email OOT) - nhân viên đọc được lý do + case.
        #     Idempotent theo (case, reason): nhiều goal OOT cùng case -> 1 record.
        for g in view.goal_outcomes:
            if g.status == "rejected":
                self.store.create_escalation(
                    new_id("esc"), case_id, "OUT_OF_SCOPE",
                    f"goal {g.goal_id} ngoài phạm vi hosting tự động",
                    trace_refs=[], goal_id=g.goal_id,
                    next_step="nhân viên định tuyến thủ công (hoá đơn, pháp lý, nhân sự...)")
        self.store.update_case(case_id, processing_state=view.processing_state)

        # 5b) GHI DRAFT VÀO OUTBOX (mảnh 3/3 Gmail) - để OutboxDispatcher
        #      dispatch về sau. Dedup idempotent: UNIQUE(case,kind,hash) ->
        #      cùng nội dung không gửi trùng. recipient = người gửi mail.
        outbox_id = new_id("out")
        revision = self.store.build_case_view(case_id).plan_revision
        ohash = OutboxDispatcher.outcome_hash(
            case_id, revision, notification_kind, draft.email + "\n" + msg.msg_id)
        # (19/11) Subject tra loi: "Re: <subject khach san that>" - khong lo
        # id case noi bo. Neu khach khong gui subject -> neu chung, van an.
        default_subject = "Tra loi yeu cau hoi cho"
        if immediate_result:
            default_subject = "Cập nhật yêu cầu hỗ trợ" if combined_result else "Kết quả kiểm tra website"
        subject = "Re: " + self._clean_subject(msg.subject) if msg.subject else default_subject
        self.store.enqueue_outbox(outbox_id, case_id, msg.sender,
                                  subject, draft.email, notification_kind, ohash,
                                  inbound_msg_id=msg.msg_id)
        if immediate_result:
            self.persist_case_trace(case_id, draft_trace, key="result_draft")

        # 6) Jev decision arm (tùy bật; chỉ đối chiếu, không quyết định)
        jev_rec = self._jev_record(body)
        self._remember_message(msg, case_id, body)
        self._persist_trace(case_id, msg.msg_id, trace)
        self.persist_case_trace(case_id, trace)

        self.inbox.mark_processed(msg.msg_id, case_id)
        return ProcessRecord(
            msg_id=msg.msg_id, case_id=case_id, status="processed",
            email=draft.email, state=view.processing_state.value,
            grounded=draft.ok, goals=len(goals), jev=jev_rec,
            outbox_id=outbox_id, retrieval_trace=trace)

    @staticmethod
    def _clean_subject(subject: str) -> str:
        """Loai prefix ki thuat/ki dau ngoac vuong (vd '[Khach hang]') de
        subject tra loi trong sang ('Re: minhanh.vn su coc' thay vi
        'Re: [Khach hang] minhanh.vn su coc'). Chi loai dau, giu phan
        van an."""
        import re
        return re.sub(r"^\s*(?:(?:re\s*:|\[[^\]]*\])\s*)+", "", subject, flags=re.I)

    def _draft_oot_only(self) -> str:
        from .email_skills import draft_section, out_of_scope_facts
        secs = draft_section(self.skills["oot"], out_of_scope_facts())
        return compose_email([secs], ["oot"])

    def _jev_record(self, text: str) -> Optional[Dict[str, Any]]:
        """Đối chiếu Jev (nếu bật + chạy được): label + agreement với rules."""
        if not self.jev_enabled or self.jev is None:
            return None
        dec = self.jev.classify_intent(text, request_id="mail-processor")
        if not dec.available:
            return {"used": False, "reason": dec.reason or "jev_unavailable",
                    "label": None, "agreement": None}
        # CỔNG CHỐNG BỊA (P7c fix): label chỉ được dùng khi conf >= 0.7;
        # thấp -> label=None (ghi nhận, KHÔNG bịa; system sẽ hỏi khách).
        gated = JevArm.gated_label(dec)
        rules_intent = classify_by_rules_main(text).intent.value
        return {"used": True, "label": gated,
                "raw_label": dec.label,
                "agreement": (gated == rules_intent) if gated else None,
                "confidence": dec.confidence,
                "gated": gated is not None}


from .intent_router import classify_by_rules as classify_by_rules_main  # noqa: E402
