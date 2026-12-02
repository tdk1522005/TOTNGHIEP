"""
Action registry v2 (tài liệu bàn giao §9): allowlist action có Pydantic
arguments, handler cố định, nhóm read/write, preconditions/postconditions.

LLM KHÔNG truyền URL tùy ý hay shell command. Engine chọn action từ workflow đã
đăng ký, không phải từ nội dung email (acceptance A21: email/KB chứa lệnh bỏ
qua luật không được thay tool registry / policy / actor).

Mỗi handler trả HandlerOutcome với status + wait_reason (nếu có) + result.
Result là "bằng chứng đã thực thi" - sau này response sẽ chỉ dùng các kết quả
này, không dùng lời LLM làm bằng chứng.
"""

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional

from ..business.hosting_policy import POLICY_VERSION as HOSTING_POLICY_VERSION
from ..clock import parse_iso
from ..models.v2 import ActionResult, ActionStatus, WaitReason
from ..storage.sqlite_store import SQLiteStore, new_id


@dataclass
class HandlerContext:
    store: SQLiteStore
    clock: Any
    case_id: str
    customer_id: Optional[str]
    actor: Optional[str]
    goal: Any
    results: Dict[str, Any]          # task_id -> result dict của các task trước
    now: datetime
    hosting_svc: Any = None          # HostingService (phương án B: lớp nghiệp vụ duy nhất)
    backend: Any = None               # HostingBackend: sim|ssh (None = thuần DB, test xanh)
    approval_timeout_seconds: int = 24 * 3600
    restart_probe_seconds: int = 0

    def goal_entity(self, name: str, default: Any = None) -> Any:
        if self.goal is not None:
            return self.goal.entities.get(name, default)
        return default

    def goal_constraint(self, name: str, default: Any = None) -> Any:
        if self.goal is not None:
            for c in self.goal.constraints:
                if c.startswith(name + "="):
                    return c.split("=", 1)[1]
        return default

    def prior(self, task_purpose: str) -> Optional[Dict[str, Any]]:
        """Lấy result của task trước theo purpose (key trong results)."""
        for tid, res in self.results.items():
            if res.get("_purpose") == task_purpose:
                return res
        return None

    def record_read(self, task, purpose: str, outputs: Dict[str, Any],
                    error_code: Optional[str] = None) -> str:
        """Ghi receipt cho action nhóm READ.

        Cần thiết vì điều kiện workflow (vd diagnosis_is=DEVICE_LIMIT) đọc kết
        quả qua receipt - nếu READ action không ghi receipt thì compiler/engine
        không có gì để đánh giá điều kiện, và task phụ thuộc sẽ bị kẹt.
        Đây là "bằng chứng đã đọc", không phải mutation nghiệp vụ.
        """
        receipt_id = new_id("rcp")
        action = ActionResult(
            action_id=new_id("act"), action_type=purpose,
            status=ActionStatus.FAILED if error_code else ActionStatus.SUCCEEDED,
            business_object_ids=[],
            outputs={**outputs, "_purpose": purpose,
                     "goal_id": self.goal.goal_id if self.goal else None},
            receipt_id=receipt_id, error_code=error_code,
        )
        action_key = f"read:{purpose}:{self.case_id}:{task.task_id}"
        self.store.insert_receipt(receipt_id, action, action_key,
                                  self.case_id,
                                  self.goal.goal_id if self.goal else None,
                                  task.task_id)
        return receipt_id


@dataclass
class HandlerOutcome:
    status: str                     # succeeded | waiting | retry_failed | terminal_failed | outcome_unknown
    result: Dict[str, Any] = field(default_factory=dict)
    wait_reason: Optional[str] = None
    wait_detail: Optional[str] = None
    error_code: Optional[str] = None
    retryable: bool = False
    receipt_id: Optional[str] = None
    action_key: Optional[str] = None
    business_object_ids: List[str] = field(default_factory=list)
    next_attempt_at: Optional[datetime] = None  # retry tại mốc cụ thể (vd chờ SLA restart)

    @property
    def is_success(self) -> bool:
        return self.status == "succeeded"


@dataclass
class ActionSpec:
    name: str
    handler: Callable
    group: str                      # read | write
    retryable: bool = False
    description: str = ""


class ActionRegistry:
    """Allowlist các action được phép. Handler cố định, không do LLM chọn."""

    def __init__(self):
        self._actions: Dict[str, ActionSpec] = {}
        self._register_builtin()

    def register(self, name: str, handler: Callable, group: str,
                 retryable: bool = False, description: str = "") -> None:
        self._actions[name] = ActionSpec(name, handler, group, retryable, description)

    def get(self, name: str) -> Optional[ActionSpec]:
        return self._actions.get(name)

    def names(self) -> List[str]:
        return sorted(self._actions.keys())

    # ------------------------------------------------------ handlers builtin
    def _register_builtin(self) -> None:
        # PHƯƠNG ÁN B (06/11): allowlist = 7 action hosting (lớp PDFDesk vô hiệu).
        # Bảng allowlist này chính là "mào chong quan tri may chu" - mọi action
        # là SELECT/UPDATE trên bang site_instances SQLite, không SSH/config.
        self.register("hosting.plan.lookup", self._hh_plan_lookup, "read")
        self.register("hosting.site.check", self._hh_site_check, "read")
        self.register("hosting.postcondition.verify", self._hh_postcondition_verify, "read")
        self.register("hosting.service.restart", self._hh_service_restart, "write", retryable=True)
        self.register("hosting.backup.take", self._hh_backup_take, "write")
        self.register("hosting.backup.select", self._hh_backup_select, "read")
        self.register("hosting.backup.restore", self._hh_backup_restore, "write")
        self.register("hosting.order.create", self._hh_order_create, "write", retryable=True)
        self.register("hosting.site.issue", self._hh_site_issue, "write")
        # (17/11) Tai khoan quan tri: doi mat khau (write) + hau kiem (read)
        self.register("hosting.account.change_password",
                      self._hh_account_change_password, "write", retryable=True)
        self.register("hosting.account.verify", self._hh_account_verify, "read")

    # ============================================================ HOSTING
    # Lớp hosting - LỚP NGHIỆP VỤ DUY NHẤT (phương án B, 06/11:
    # lớp PDFDesk đã vô hiệu hoàn toàn).
    # Handler cố định, LLM không tự chọn action (A21). Mọi thao tác đều là
    # SELECT/UPDATE trên bảng SQLite của lớp hosting - không SSH, không lệnh hệ
    # thống (rào "giới hạn thao tác" của thầy).

    def _hosting_of(self, ctx: HandlerContext):
        """Lấy HostingService. Nếu chưa cấu -> lỗi cấu hình, không crash."""
        if ctx.hosting_svc is None:
            return None
        return ctx.hosting_svc

    def _hh_plan_lookup(self, ctx: HandlerContext, task) -> HandlerOutcome:
        """Đọc catalog gói hosting (giá từ DB, KHÔNG để LLM trả lời)."""
        svc = self._hosting_of(ctx)
        if svc is None:
            return HandlerOutcome("terminal_failed", error_code="HOSTING_NOT_CONFIGURED")
        plan_id = ctx.goal_entity("plan_id")
        if plan_id:
            plan = svc.lookup_plan(plan_id)
            if plan is None:
                return HandlerOutcome("terminal_failed", error_code="PLAN_NOT_FOUND")
            rid = ctx.record_read(task, "hosting.plan.lookup", {"plan": plan})
            return HandlerOutcome("succeeded",
                                  result={"_purpose": "hosting.plan.lookup",
                                          "plan": plan},
                                  receipt_id=rid)
        plans = svc.list_plans()
        rid = ctx.record_read(task, "hosting.plan.lookup", {"catalog": plans})
        return HandlerOutcome("succeeded",
                              result={"_purpose": "hosting.plan.lookup",
                                      "catalog": plans},
                              receipt_id=rid)

    def _hh_site_check(self, ctx: HandlerContext, task) -> HandlerOutcome:
        """Kiểm tra website: inspect + chẩn đoán (đọc trạng thái thật trong DB)."""
        svc = self._hosting_of(ctx)
        if svc is None:
            return HandlerOutcome("terminal_failed", error_code="HOSTING_NOT_CONFIGURED")
        instance_id = ctx.goal_entity("instance_id")
        if instance_id is None:
            unmatched = ctx.goal_entity("unmatched_domains", [])
            suggested = ctx.goal_entity("suggested_domain")
            if suggested:
                return HandlerOutcome("waiting", wait_reason="customer_info",
                                      wait_detail=f"Quý khách có muốn nói đến {suggested} không? Vui lòng xác nhận tên miền")
            if ctx.goal_entity("ambiguous_domains"):
                return HandlerOutcome("waiting", wait_reason="customer_info",
                                      wait_detail="Vui lòng xác nhận tên miền cần xử lý trong yêu cầu này")
            if unmatched:
                target = f"Tên miền {unmatched[0]}" if len(unmatched) == 1 else "Các tên miền đã cung cấp"
                return HandlerOutcome(
                    "waiting", wait_reason="customer_info",
                    wait_detail=(f"{target} không thuộc tài khoản của Quý khách. "
                                 "Vui lòng gửi tên miền đã đăng ký với tài khoản này"),
                    result={"_purpose": "hosting.site.check", "missing_fields": ["instance_id"]},
                )
            # Không nêu website cụ thể -> lấy website của khách (để biết cần
            # hỏi lại khách website nào).
            insts = svc.list_instances(ctx.customer_id) if ctx.customer_id else []
            if not insts:
                return HandlerOutcome("waiting", wait_reason="customer_info",
                                      wait_detail=("Chúng tôi chưa xác định được website cần kiểm tra. "
                                                   "Vui lòng cung cấp tên miền của website"),
                                      result={"_purpose": "hosting.site.check",
                                              "missing_fields": ["instance_id"]})
            if len(insts) > 1:
                return HandlerOutcome("waiting", wait_reason="customer_info",
                                      wait_detail=("Tài khoản của Quý khách có nhiều website. "
                                                   "Vui lòng cho biết tên miền cần kiểm tra"),
                                      result={"_purpose": "hosting.site.check",
                                              "missing_fields": ["instance_id"],
                                              "instances": [i["instance_id"]
                                                            for i in insts]})
            instance_id = insts[0]["instance_id"]
        out = svc.inspect_instance(instance_id, ctx.customer_id)
        if not out["ok"]:
            return HandlerOutcome("terminal_failed", error_code=out["error_code"],
                                  result={"_purpose": "hosting.site.check",
                                          "error_code": out["error_code"]})
        diag = svc.diagnose(instance_id, ctx.now,
                            sync_status=ctx.goal_entity("requested_operation") != "site_check")
        # (14/11) Them so that vao receipt (tinh ten goi/quota) -> fact pool
        # -> email tra loi CO SO (moi so phai nam trong fact, de grounding).
        # (17/11) Neu co backend that: 'live_check' (HTTP that) cung la fact.
        rid = ctx.record_read(task, "hosting.site.check",
                              {"instance": out["instance"],
                               "diagnosis": diag["diagnosis"],
                               "live_check": diag.get("live_check"),
                               "instance_id": instance_id,
                               "plan_name": out.get("plan_name"),
                               "quota_used_pct": out.get("quota_used_pct"),
                               "quota_limit_mb": out.get("quota_limit_mb")})
        return HandlerOutcome("succeeded",
                              result={"_purpose": "hosting.site.check",
                                      "instance": out["instance"],
                                      "instance_id": instance_id,
                                      "diagnosis": diag["diagnosis"],
                                      "live_check": diag.get("live_check"),
                                      "plan_name": out.get("plan_name"),
                                      "quota_used_pct": out.get("quota_used_pct"),
                                      "quota_limit_mb": out.get("quota_limit_mb")},
                              receipt_id=rid)

    def _hh_postcondition_verify(self, ctx: HandlerContext, task) -> HandlerOutcome:
        """Hậu kiểm sau write action: đọc lại trạng thái thật và ghi verdict.

        Không suy ra thành công từ receipt của restart/restore; chỉ verdict
        SUCCESS khi instance thực tế active, ngược lại FAILED + escalation.
        Đây là ranh giới report-vs-orchestration: action -> hậu điều kiện.
        """
        svc = self._hosting_of(ctx)
        if svc is None:
            return HandlerOutcome("terminal_failed", error_code="HOSTING_NOT_CONFIGURED")
        instance_id = ctx.goal_entity("instance_id")
        if instance_id is None:
            for purpose in ("hosting.site.check.2", "hosting.site.check"):
                prior = ctx.prior(purpose)
                if prior and prior.get("instance_id"):
                    instance_id = prior["instance_id"]
                    break
        if instance_id is None:
            return HandlerOutcome("waiting", wait_reason="customer_info",
                                  wait_detail="thiếu website để kiểm chứng hậu điều kiện",
                                  result={"_purpose": "hosting.postcondition.verify",
                                          "missing_fields": ["instance_id"]})
        inst = svc.get_instance(instance_id)
        diag = None
        if inst is None:
            verdict, diagnosis = "FAILED", "UNKNOWN_CONTRACT"
        else:
            diag = svc.diagnose(instance_id, ctx.now)
            diagnosis = diag.get("diagnosis")
            verdict = "SUCCESS" if inst.get("status") == "active" else "FAILED"
        restore = ctx.prior("hosting.backup.restore")
        content_check = None
        expected_hash = restore.get("content_sha256") if restore else None
        requires_content = restore and (expected_hash or getattr(ctx.backend, "site_data", None) is not None)
        if requires_content:
            content_check = (ctx.backend.check_content(inst)
                             if inst and getattr(ctx.backend, "site_data", None) is not None else {})
            live = (diag or {}).get("live_check") or {}
            verified = (live.get("http_status") == 200 and content_check.get("http_status") == 200
                        and bool(expected_hash) and content_check.get("content_sha256") == expected_hash)
            verdict = "SUCCESS" if verified else "FAILED"
        out = {"_purpose": "hosting.postcondition.verify",
               "instance_id": instance_id, "verdict": verdict,
               "diagnosis": diagnosis,
               "observed_status": inst.get("status") if inst else None,
               "live_check": diag.get("live_check") if diag else None}
        if restore:
            out.update(backup_id=restore["backup_id"], content_check=content_check,
                       expected_content_sha256=restore.get("content_sha256"))
        failed = verdict == "FAILED"
        rid = ctx.record_read(task, "hosting.postcondition.verify", out,
                              error_code="POSTCONDITION_FAILED" if failed else None)
        if verdict == "FAILED":
            refs = [r["receipt_id"] for r in ctx.store.get_receipts(ctx.case_id)]
            ctx.store.create_escalation(
                new_id("esc"), ctx.case_id, "POSTCONDITION_FAILED",
                f"hậu kiểm thất bại: website {instance_id} còn {inst.get('status') if inst else 'unknown'}",
                refs, goal_id=ctx.goal.goal_id if ctx.goal else None,
                next_step="nhân viên kỹ thuật điều tra hoặc đề xuất restore")
        return HandlerOutcome("terminal_failed" if failed else "succeeded",
                              error_code="POSTCONDITION_FAILED" if failed else None,
                              result=out, receipt_id=rid, business_object_ids=[instance_id])

    def _hh_service_restart(self, ctx: HandlerContext, task) -> HandlerOutcome:
        """Khởi động lại website. CÓ ĐỘ TRỄ SLA 5 phút -> chờ, không báo thành công.

        Nhánh chờ ở đây là THẬT: restart() trả status=restarting, chỉ khi clock
        đi qua ready_at mới settle được thành active/down.
        """
        svc = self._hosting_of(ctx)
        if svc is None:
            return HandlerOutcome("terminal_failed", error_code="HOSTING_NOT_CONFIGURED")
        instance_id = ctx.goal_entity("instance_id")
        if instance_id is None:
            insp = ctx.prior("hosting.site.check")
            if insp and insp.get("instance_id"):
                instance_id = insp["instance_id"]
        if instance_id is None:
            return HandlerOutcome("waiting", wait_reason="customer_info",
                                  wait_detail=("thiếu thông tin website (domain), vui lòng xác nhận tên website cần hỗ trợ"),
                                  result={"_purpose": "hosting.service.restart",
                                          "missing_fields": ["instance_id"]})
        if ctx.customer_id is None:
            return HandlerOutcome("terminal_failed", error_code="NO_CUSTOMER")
        # Follow the accepted command for this task, even if another case
        # observed the website up before this task was due.
        receipts = ctx.store.connect().execute(
            "SELECT receipt_id, outputs FROM action_receipts WHERE task_id=?"
            " AND action_type='hosting.service.restart' ORDER BY created_at",
            (task.task_id,),
        ).fetchall()
        accepted = None
        for row in receipts:
            outputs = json.loads(row["outputs"])
            if outputs.get("settled_at"):
                return HandlerOutcome("succeeded", result=outputs, receipt_id=row["receipt_id"])
            if outputs.get("restarted_at"):
                accepted = outputs
        if accepted:
            return self._hh_settle_restart(ctx, task, svc, instance_id, accepted)

        # Check policy before the backend command and keep the reservation
        # and receipt consistent across workers.
        rapid = ctx.restart_probe_seconds > 0 and getattr(ctx.backend, "name", None) == "localweb"
        with ctx.store.transaction():
            check = svc.check_restart(instance_id, ctx.customer_id, ctx.now)
            if not check["ok"]:
                return HandlerOutcome("terminal_failed", error_code=check["error_code"],
                                      result={"_purpose": "hosting.service.restart", **check})
            backend_result = None
            if ctx.backend is not None and ctx.backend.name != "sim":
                if ctx.backend.name == "localweb":
                    backend_result = ctx.backend.restart_service(check["instance"], operation_id=task.task_id)
                else:
                    backend_result = ctx.backend.restart_service(check["instance"])
                if not backend_result.get("ok"):
                    status = "retry_failed" if ctx.backend.name == "localweb" else "terminal_failed"
                    return HandlerOutcome(status, retryable=status == "retry_failed",
                                          error_code="VPS_RESTART_FAILED",
                                          result={"_purpose": "hosting.service.restart",
                                                  "instance_id": instance_id, "ssh": backend_result})
            out = svc.restart(instance_id, ctx.customer_id, ctx.now, outcome_seed=ctx.case_id,
                              first_probe_seconds=2 if rapid else None)
            action_key = f"hosting.restart:{task.task_id}"
            receipt_id = new_id("rcp")
            outputs = {
                "_purpose": "hosting.service.restart", "instance_id": instance_id,
                "status": out["status"], "restarted_at": out["restarted_at"],
                "ready_at": out["ready_at"], "sla_minutes": 0 if rapid else out["sla_minutes"],
                "ssh": backend_result, "goal_id": task.goal_id, "goal_ids": [task.goal_id],
            }
            if rapid:
                outputs["probe_until"] = (ctx.now + timedelta(seconds=ctx.restart_probe_seconds)).isoformat()
            action = ActionResult(
                action_id=new_id("act"), action_type="hosting.service.restart",
                status=ActionStatus.SUCCEEDED, business_object_ids=[instance_id],
                outputs=outputs, receipt_id=receipt_id,
            )
            ctx.store.insert_receipt(receipt_id, action, action_key, ctx.case_id, task.goal_id, task.task_id)
        # CHƯA xong: còn trong cửa sổ SLA -> chờ tới đúng mốc ready_at
        ready_at = parse_iso(out["ready_at"])
        detail = ("đã gửi lệnh, đang kiểm tra website hoạt động lại" if rapid else
                  f"restart đang chờ SLA {out['sla_minutes']}p, hiệu lực lúc {out['ready_at']}")
        return HandlerOutcome("waiting", wait_reason="dependency",
                              wait_detail=detail,
                              result={"_purpose": "hosting.service.restart",
                                      "instance_id": instance_id,
                                      "status": out["status"],
                                      "ready_at": out["ready_at"]},
                              receipt_id=receipt_id, action_key=action_key,
                              business_object_ids=[instance_id],
                              next_attempt_at=ready_at)

    def _hh_settle_restart(self, ctx: HandlerContext, task, svc,
                           instance_id: str, request: dict) -> HandlerOutcome:
        """Chốt kết quả restart SAU khi đã qua cửa sổ SLA (hậu điều kiện H3).

        Chưa qua SLA -> vẫn chờ (mốc hẹn giờ = ready_at).
        Qua SLA + thành công -> succeeded (website active).
        Qua SLA + thất bại -> terminal_failed (website vẫn down) - đây là
        nhánh "sự cố sau restart" thật, KHÔNG được báo là đã khỏi.
        """
        # (17/11) backend that: settle_restart tu goi check_live (HTTP that)
        # -> chi noi 'active' khi VPS that tra HTTP 200 (ground truth).
        deadline = request.get("probe_until")
        settled = svc.settle_restart(instance_id, ctx.now, requested_at=request.get("restarted_at"),
                                     probe_until=parse_iso(deadline) if deadline else None)
        if not settled["ok"]:
            if settled["error_code"] in ("SLA_NOT_ELAPSED", "RESTART_RECOVERING"):
                ready_at = settled.get("ready_at")
                return HandlerOutcome("waiting", wait_reason="dependency",
                                      wait_detail="đang chờ website truy cập lại",
                                      result={"_purpose": "hosting.service.restart",
                                              "instance_id": instance_id,
                                              "status": "restarting",
                                              "ready_at": ready_at},
                                      next_attempt_at=parse_iso(ready_at)
                                      if ready_at else None)
            return HandlerOutcome("terminal_failed",
                                  error_code=settled["error_code"],
                                  result={"_purpose": "hosting.service.restart",
                                          "error_code": settled["error_code"]})
        action_key = f"hosting.restart.settle:{task.task_id}"
        receipt_id = new_id("rcp")
        action = ActionResult(
            action_id=new_id("act"), action_type="hosting.service.restart",
            status=ActionStatus.SUCCEEDED,
            business_object_ids=[instance_id],
            outputs={"_purpose": "hosting.service.restart",
                     "instance_id": instance_id,
                     "status": settled["status"],
                     "settled_at": settled["settled_at"],
                     "live_check": settled.get("live_check"),
                     "goal_id": ctx.goal.goal_id if ctx.goal else None,
                     "goal_ids": [ctx.goal.goal_id] if ctx.goal else []},
            receipt_id=receipt_id,
        )
        ctx.store.insert_receipt(receipt_id, action, action_key,
                                 ctx.case_id,
                                 ctx.goal.goal_id if ctx.goal else None,
                                 task.task_id)
        return HandlerOutcome("succeeded",
                              result={"_purpose": "hosting.service.restart",
                                      "instance_id": instance_id,
                                      "status": settled["status"]},
                              receipt_id=receipt_id, action_key=action_key,
                              business_object_ids=[instance_id])

    def _hh_backup_take(self, ctx: HandlerContext, task) -> HandlerOutcome:
        """Tạo bản sao lưu (giới hạn 1 lần/24h, giữ 7 bản gần nhất)."""
        svc = self._hosting_of(ctx)
        if svc is None:
            return HandlerOutcome("terminal_failed", error_code="HOSTING_NOT_CONFIGURED")
        instance_id = ctx.goal_entity("instance_id")
        if instance_id is None:
            insp = ctx.prior("hosting.site.check")
            if insp and insp.get("instance_id"):
                instance_id = insp["instance_id"]
        if instance_id is None:
            return HandlerOutcome("waiting", wait_reason="customer_info",
                                  wait_detail=("thiếu thông tin website (domain), vui lòng xác nhận tên website cần hỗ trợ"),
                                  result={"_purpose": "hosting.backup.take",
                                          "missing_fields": ["instance_id"]})
        out = svc.take_backup(instance_id, ctx.customer_id, ctx.now)
        if not out["ok"]:
            if out["error_code"] == "BACKUP_COOLDOWN_ACTIVE":
                return HandlerOutcome("terminal_failed",
                                      error_code=out["error_code"],
                                      result={"_purpose": "hosting.backup.take",
                                              "error_code": out["error_code"]})
            return HandlerOutcome("terminal_failed", error_code=out["error_code"],
                                  result={"_purpose": "hosting.backup.take",
                                          "error_code": out["error_code"]})
        action_key = f"hosting.backup.take:{out['backup_id']}"
        receipt_id = new_id("rcp")
        action = ActionResult(
            action_id=new_id("act"), action_type="hosting.backup.take",
            status=ActionStatus.SUCCEEDED,
            business_object_ids=[instance_id],
            outputs={"_purpose": "hosting.backup.take",
                     "instance_id": instance_id,
                     "backup_id": out["backup_id"],
                     "size_mb": out["size_mb"],
                     "goal_id": ctx.goal.goal_id if ctx.goal else None,
                     "goal_ids": [ctx.goal.goal_id] if ctx.goal else []},
            receipt_id=receipt_id,
        )
        ctx.store.insert_receipt(receipt_id, action, action_key,
                                 ctx.case_id,
                                 ctx.goal.goal_id if ctx.goal else None,
                                 task.task_id)
        return HandlerOutcome("succeeded",
                              result={"_purpose": "hosting.backup.take",
                                      "instance_id": instance_id,
                                      "backup_id": out["backup_id"],
                                      "size_mb": out["size_mb"]},
                              receipt_id=receipt_id, action_key=action_key,
                              business_object_ids=[instance_id])

    def _hh_backup_select(self, ctx: HandlerContext, task) -> HandlerOutcome:
        """Record a stable target before asking for approval."""
        svc = self._hosting_of(ctx)
        purpose = "hosting.backup.select"
        if svc is None:
            return HandlerOutcome("terminal_failed", error_code="HOSTING_NOT_CONFIGURED")
        checked = ctx.prior("hosting.site.check") or {}
        instance_id = ctx.goal_entity("instance_id") or checked.get("instance_id")
        instance = svc.get_instance(instance_id) if instance_id else None
        domains = ctx.goal_entity("restore_domains") or []
        if (not instance or instance["customer_id"] != ctx.customer_id
                or (domains and domains != [str(instance.get("domain") or "").lower()])):
            return HandlerOutcome("waiting", wait_reason="customer_info",
                                  wait_detail="vui lòng xác nhận tên website cần khôi phục")

        backups = [b for b in svc.list_backups(instance_id) if b["customer_id"] == ctx.customer_id]
        if not backups:
            detail = f"Hiện chưa có bản sao khả dụng cho {instance['domain']}"
            rid = ctx.record_read(task, purpose, {"instance_id": instance_id, "backup_notice": detail})
            return HandlerOutcome("terminal_failed", error_code="BACKUP_UNAVAILABLE", receipt_id=rid)
        explicit = ctx.goal_entity("backup_id")
        history = None
        clarify = "vui lòng xác nhận mã hoặc ngày của bản sao cần khôi phục"
        if ctx.goal_entity("backup_reference_invalid"):
            return HandlerOutcome("waiting", wait_reason="customer_info",
                                  wait_detail="Mã hoặc ngày bản sao không hợp lệ. Vui lòng nhập lại mã bản sao hoặc ngày")
        if ctx.goal_entity("backup_selection_ambiguous"):
            return HandlerOutcome("waiting", wait_reason="customer_info", wait_detail=clarify)
        if ctx.goal_entity("backup_before_last_restore"):
            clarify = "chưa xác định được bản sao trước lần khôi phục; vui lòng xác nhận mốc dữ liệu muốn quay về"
            history = self._previous_restore(ctx, instance_id, instance.get("restored_at"))
            if not history or (explicit and explicit != history["safety_backup_id"]):
                return HandlerOutcome("waiting", wait_reason="customer_info", wait_detail=clarify)
            explicit = history["safety_backup_id"]
        if explicit:
            backups = [b for b in backups if b["backup_id"] == explicit]
        else:
            backups = [b for b in backups if not b["backup_id"].startswith("safety_")]
        cutoff = ctx.goal_entity("backup_before")
        date_filter = cutoff or ctx.goal_entity("backup_date")
        if date_filter:
            try:
                day = parse_iso(date_filter)
            except (TypeError, ValueError, AttributeError):
                return HandlerOutcome("waiting", wait_reason="customer_info",
                                      wait_detail="vui lòng xác nhận ngày của bản sao cần khôi phục")
            if cutoff:
                backups = [b for b in backups if parse_iso(b["created_at"]) < day][:1]
            else:
                backups = [b for b in backups if day <= parse_iso(b["created_at"]) < day + timedelta(days=1)]
        if not backups and (explicit or date_filter):
            clarify = "Mã hoặc ngày không khớp bản sao nào của website. Vui lòng kiểm tra và gửi lại"
        if not backups or (len(backups) > 1 and not ctx.goal_entity("backup_latest")):
            return HandlerOutcome("waiting", wait_reason="customer_info",
                                  wait_detail=clarify)

        backup = backups[0]
        target = {"instance_id": instance_id, "domain": instance.get("domain"),
                  "backup_id": backup["backup_id"], "backup_created_at": backup["created_at"]}
        content_store = getattr(ctx.backend, "site_data", None)
        content = None
        if content_store is not None:
            try:
                content = content_store.snapshot_info(instance_id, backup["backup_id"])
            except sqlite3.Error:
                content = None
        if history:
            if not content or content["content_sha256"] != history["safety_content_sha256"]:
                return HandlerOutcome("waiting", wait_reason="customer_info", wait_detail=clarify)
            target["referenced_restore_case_id"] = history["case_id"]
        if content_store is not None:
            if content is None:
                return HandlerOutcome("terminal_failed", error_code="BACKUP_CONTENT_UNAVAILABLE")
            target.update(content)
        receipt = ctx.record_read(task, purpose, target)
        return HandlerOutcome("succeeded", result=target, receipt_id=receipt)

    def _previous_restore(self, ctx: HandlerContext, instance_id: str,
                          restored_at: Optional[str]) -> Optional[Dict[str, Any]]:
        """Resolve the last recorded write for this customer and instance."""
        if not restored_at:
            return None
        row = ctx.store.connect().execute(
            "SELECT r.case_id, r.outputs FROM action_receipts r JOIN cases c ON c.case_id=r.case_id"
            " WHERE c.customer_id=? AND r.case_id<>? AND r.action_type='hosting.backup.restore'"
            " AND r.status='succeeded' AND json_extract(r.outputs,'$.instance_id')=?"
            " ORDER BY r.created_at DESC, r.rowid DESC LIMIT 1",
            (ctx.customer_id, ctx.case_id, instance_id),
        ).fetchone()
        if row is None:
            return None
        receipt = json.loads(row["outputs"])
        if (receipt.get("restored_at") != restored_at or not receipt.get("safety_backup_id")
                or not receipt.get("safety_content_sha256")):
            return None
        return {**receipt, "case_id": row["case_id"]}

    def _hh_backup_restore(self, ctx: HandlerContext, task) -> HandlerOutcome:
        """Khôi phục dữ liệu - LUÔN cần người duyệt (hành động ghi đè).

        Service KHÔNG tự duyệt: nhận approval_id từ bên ngoài. Chưa có approval
        -> tạo approval + chờ, KHÔNG ghi đè dữ liệu đang chạy.
        """
        svc = self._hosting_of(ctx)
        if svc is None:
            return HandlerOutcome("terminal_failed", error_code="HOSTING_NOT_CONFIGURED")
        target = ctx.prior("hosting.backup.select")
        if not target:
            return HandlerOutcome("waiting", wait_reason="customer_info",
                                  wait_detail="vui lòng gửi yêu cầu mới với mã bản sao cần khôi phục")
        instance_id, backup_id = target["instance_id"], target["backup_id"]
        expected_hash = target.get("content_sha256")
        if expected_hash and getattr(ctx.backend, "site_data", None) is None:
            return HandlerOutcome("terminal_failed", error_code="RESTORE_BACKEND_CHANGED")
        args = [instance_id, backup_id, expected_hash]
        approval_id = self._approved_approval_for_args(ctx, task, args)
        if not approval_id:
            return self._request_approval(
                ctx, task, "RESTORE_DESTRUCTIVE", args,
                wait_detail="khôi phục dữ liệu ghi đè - cần nhân viên duyệt",
                result_extra={**target, "_purpose": "hosting.backup.restore"},
            )
        action_key = f"hosting.backup.restore:{approval_id}"
        previous = ctx.store.find_receipt_by_action_key(action_key)
        if previous:
            return HandlerOutcome("succeeded", result=json.loads(previous["outputs"]),
                                  receipt_id=previous["receipt_id"], action_key=action_key,
                                  business_object_ids=[instance_id])
        try:
            out = svc.restore(instance_id, backup_id, ctx.customer_id, ctx.now,
                              approval_id=approval_id, expected_hash=expected_hash)
        except sqlite3.OperationalError:
            return HandlerOutcome("retry_failed", error_code="RESTORE_STORAGE_BUSY")
        if not out["ok"]:
            return HandlerOutcome("retry_failed" if out.get("retryable") else "terminal_failed",
                                  error_code=out["error_code"],
                                  result={"_purpose": "hosting.backup.restore",
                                          "error_code": out["error_code"]})
        receipt_id = new_id("rcp")
        applied = {k: out[k] for k in ("content_sha256", "content_version", "safety_backup_id",
                                        "previous_version", "safety_content_sha256") if k in out}
        outputs = {**target, **applied, "_purpose": "hosting.backup.restore",
                   "restored_at": out["restored_at"], "approval_id": approval_id,
                   "goal_id": ctx.goal.goal_id if ctx.goal else None}
        action = ActionResult(
            action_id=new_id("act"), action_type="hosting.backup.restore",
            status=ActionStatus.SUCCEEDED,
            business_object_ids=[instance_id],
            outputs=outputs,
            receipt_id=receipt_id,
        )
        ctx.store.insert_receipt(receipt_id, action, action_key,
                                 ctx.case_id,
                                 ctx.goal.goal_id if ctx.goal else None,
                                 task.task_id)
        return HandlerOutcome("succeeded",
                              result=outputs,
                              receipt_id=receipt_id, action_key=action_key,
                              business_object_ids=[instance_id])

    # ---------------------------------------------- approval (5 ngưỡng)
    def _request_approval(self, ctx: HandlerContext, task,
                           reason_code: str, args: List[Any],
                           wait_detail: str,
                           result_extra: Optional[Dict[str, Any]] = None
                           ) -> HandlerOutcome:
        """Tạo approval và trả về trạng thái CHỜ NGƯỜI DUYỆT.

        Đây là hàm DÙNG CHUNG cho cả 5 ngưỡng duyệt (mục 4.2 hosting_policy):
          (1) gói VPS hoặc hợp đồng >= 12 tháng
          (2) nâng gói chênh > 2tr/tháng
          (3) gia hạn >= 24 tháng
          (4) khôi phục dữ liệu ghi đè
          (5) đổi phương thức thanh toán khi còn >= 30 ngày

        Nguyên tắc: DUYỆT TRƯỚC, HÀNH ĐỘNG SAU. Chưa duyệt -> KHÔNG ghi bất
        kỳ thay đổi nghiệp vụ nào (chỉ tạo 1 dòng approval là "bằng chứng
        đang chờ").

        Approval gắn 2 con dấu (như mọi approval trong hệ thống):
          - plan_revision : revision hiện tại của case
          - arguments_hash: hash của đúng thông số cần duyệt
        -> approval của thao tác khác / của thông số cũ KHÔNG dùng được.
        """
        import hashlib
        import json
        from ..models.v2 import Approval
        args_hash = hashlib.sha256(
            json.dumps(args, sort_keys=True, default=str).encode()
        ).hexdigest()
        case = ctx.store.get_case(ctx.case_id)
        revision = ctx.store.get_task(task.task_id)["revision"]
        if revision != case["plan_revision"]:
            return HandlerOutcome("terminal_failed", error_code="PLAN_REVISION_CHANGED")
        existing = ctx.store.connect().execute(
            "SELECT approval_id, expires_at FROM approvals WHERE case_id=? AND task_id=?"
            " AND plan_revision=? AND arguments_hash=? AND decision IS NULL"
            " AND julianday(expires_at) > julianday(?) ORDER BY created_at DESC LIMIT 1",
            (ctx.case_id, task.task_id, revision, args_hash, ctx.now.isoformat()),
        ).fetchone()
        if existing:
            approval_id = existing["approval_id"]
            expires = parse_iso(existing["expires_at"])
        else:
            expires = ctx.now + timedelta(seconds=ctx.approval_timeout_seconds)
            approval = Approval(
                approval_id=new_id("apr"), task_id=task.task_id,
                plan_revision=revision, arguments_hash=args_hash,
                policy_version=HOSTING_POLICY_VERSION, expires_at=expires,
            )
            approval_id = ctx.store.create_approval(
                approval, ctx.case_id, context={"reason": reason_code, **(result_extra or {})})
        result = {"_purpose": (result_extra or {}).get("_purpose",
                                                      "hosting.approval.request"),
                  "approval_id": approval_id,
                  "approval_reason": reason_code,
                  "needs_approval": True}
        result.update({k: v for k, v in (result_extra or {}).items()
                       if k != "_purpose"})
        return HandlerOutcome("waiting", wait_reason="approval",
                              wait_detail=wait_detail, result=result, next_attempt_at=expires)

    def _approved_approval_for_args(self, ctx: HandlerContext, task,
                                    args: List[Any]) -> Optional[str]:
        """Tìm approval ĐÃ DUYỆT khớp đúng (revision + arguments_hash)."""
        import hashlib
        import json
        args_hash = hashlib.sha256(
            json.dumps(args, sort_keys=True, default=str).encode()
        ).hexdigest()
        revision = ctx.store.get_task(task.task_id)["revision"]
        if revision != ctx.store.get_case(ctx.case_id)["plan_revision"]:
            return None
        row = ctx.store.connect().execute(
            "SELECT approval_id FROM approvals WHERE case_id=? AND task_id=? AND decision='approved'"
            " AND plan_revision=? AND arguments_hash=?"
            " AND julianday(decided_at) < julianday(expires_at)"
            " ORDER BY decided_at DESC LIMIT 1",
            (ctx.case_id, task.task_id, revision, args_hash),
        ).fetchone()
        return row["approval_id"] if row else None

    def _hh_order_create(self, ctx: HandlerContext, task) -> HandlerOutcome:
        """Tạo đơn hosting. Giá lấy từ catalog - LLM KHÔNG tự trả giá."""
        svc = self._hosting_of(ctx)
        if svc is None:
            return HandlerOutcome("terminal_failed", error_code="HOSTING_NOT_CONFIGURED")
        if ctx.customer_id is None:
            return HandlerOutcome("terminal_failed", error_code="NO_CUSTOMER")
        order_type = ctx.goal_entity("order_type", "new")
        plan_id = ctx.goal_entity("plan_id")
        from_plan_id = ctx.goal_entity("from_plan_id")
        if order_type == "upgrade":
            if from_plan_id is None:
                insp = ctx.prior("hosting.site.check")
                if insp and insp.get("instance"):
                    from_plan_id = insp["instance"].get("plan_id")
            if from_plan_id is None:
                # FALLBACK: workflow hosting_order_v1 KHÔNG có task
                # hosting.site.check (chỉ workflow support mới có), nên
                # ctx.prior() luôn None. Đọc thẳng gói hiện tại của khách
                # từ DB. BUG 06/11: thiếu bước này -> quote_upgrade(None)
                # -> fail UPGRADE_NOT_POSSIBLE thay vì hỏi khách.
                insts = svc.list_instances(ctx.customer_id)
                if len(insts) == 1:
                    from_plan_id = insts[0].get("plan_id")
                elif len(insts) > 1:
                    return HandlerOutcome(
                        "waiting", wait_reason="customer_info",
                        wait_detail="khách có nhiều website - cần chỉ rõ nâng gói nào",
                        result={"_purpose": "hosting.order.create",
                                "missing_fields": ["from_plan_id"],
                                "candidates": [i.get("instance_id")
                                               for i in insts]})
            if plan_id is None:
                return HandlerOutcome("waiting", wait_reason="customer_info",
                                      wait_detail="thiếu plan_id (gói muốn nâng)",
                                      result={"_purpose": "hosting.order.create",
                                              "missing_fields": ["plan_id"]})
            quote = svc.quote_upgrade(from_plan_id, plan_id, ctx.now)
            if quote is None:
                return HandlerOutcome("terminal_failed",
                                      error_code="UPGRADE_NOT_POSSIBLE",
                                      result={"_purpose": "hosting.order.create",
                                              "error_code": "UPGRADE_NOT_POSSIBLE"})
            amount = quote["amount_vnd"]
        else:
            if plan_id is None:
                return HandlerOutcome("waiting", wait_reason="customer_info",
                                      wait_detail="thiếu plan_id (gói muốn mua)",
                                      result={"_purpose": "hosting.order.create",
                                              "missing_fields": ["plan_id"]})
            quote = svc.quote(plan_id, ctx.now)
            if quote is None:
                return HandlerOutcome("terminal_failed", error_code="PLAN_NOT_FOUND",
                                      result={"_purpose": "hosting.order.create",
                                              "error_code": "PLAN_NOT_FOUND"})
            amount = quote["amount_vnd"]
        # ---- NGƯỠNG DUYỆT (1)(2)(3)(5) ------------------------------------
        # Gọi policy để biết thao tác này có cần người duyệt không. Chỉ khi
        # cần -> tạo approval + CHỜ, KHÔNG tạo đơn (đơn chỉ tạo sau khi duyệt
        # để tránh đơn "mồ côi" không ai theo dõi).
        term_months = int(ctx.goal_entity("term_months", 0) or 0)
        renew_months = int(ctx.goal_entity("renew_months", 0) or 0)
        days_before_expiry = int(ctx.goal_entity("days_before_expiry", 0) or 0)
        approval_reason = svc.approval_reason(
            plan_id=plan_id,
            term_months=term_months,
            upgrade_diff_vnd=(amount if order_type == "upgrade" else 0),
            renew_months=renew_months,
            days_before_expiry=days_before_expiry,
        )
        if approval_reason:
            # Thông số gắn với approval = đúng thao tác cần duyệt.
            appr_args = [ctx.customer_id, order_type, plan_id, from_plan_id,
                         amount, approval_reason]
            already = self._approved_approval_for_args(ctx, task, appr_args)
            if not already:
                return self._request_approval(
                    ctx, task, approval_reason, appr_args,
                    wait_detail=(f"{approval_reason} - cần nhân viên duyệt "
                                 f"(gói {plan_id}, {amount} VND)"),
                    result_extra={"_purpose": "hosting.order.create",
                                  "plan_id": plan_id,
                                  "order_type": order_type,
                                  "amount_vnd": amount,
                                  "approval_reason": approval_reason},
                )
            # Đã có approval đúng thông số -> tiếp tục tạo đơn.
        # ------------------------------------------------------------------
        plan_name = quote.get("name") or quote.get("to_plan_name")
        if not plan_name:
            plan_row = svc.lookup_plan(plan_id)
            plan_name = plan_row.get("name") if plan_row else plan_id
        from_plan_name = None
        if from_plan_id:
            from_row = svc.lookup_plan(from_plan_id)
            from_plan_name = from_row.get("name") if from_row else from_plan_id
        action_key = (f"hosting.order:{ctx.customer_id}:{order_type}:{plan_id}:"
                      f"{from_plan_id or '-'}:{amount}")
        if ctx.store.find_receipt_by_action_key(action_key) is not None:
            row = ctx.store.connect().execute(
                "SELECT order_id FROM orders WHERE customer_id = ? AND product_id = ?"
                " AND order_type = ? AND amount_vnd = ? AND status IN"
                " ('awaiting_payment','paid') ORDER BY created_at DESC LIMIT 1",
                (ctx.customer_id, plan_id, order_type, amount),
            ).fetchone()
            oid = row["order_id"] if row else None
            return HandlerOutcome("succeeded",
                                  result={"_purpose": "hosting.order.create",
                                          "order_id": oid, "created": False},
                                  business_object_ids=[oid] if oid else [])
        # Ràng buộc ngân sách (giống order.create cũ)
        budget = _budget_from_goal(ctx)
        if budget is not None and amount > budget:
            return HandlerOutcome("skipped",
                                  wait_detail=f"quote {amount} vượt budget {budget}",
                                  result={"_purpose": "hosting.order.create",
                                          "created": False,
                                          "reason": "BUDGET_EXCEEDED"})
        order_id = svc.create_order(ctx.case_id, ctx.customer_id, plan_id,
                                    order_type, amount, from_plan_id, ctx.now)
        if order_id is None:
            return HandlerOutcome("retry_failed", retryable=True,
                                  error_code="ORDER_CREATE_FAILED",
                                  result={"_purpose": "hosting.order.create",
                                          "error_code": "ORDER_CREATE_FAILED"})
        receipt_id = new_id("rcp")
        action = ActionResult(
            action_id=new_id("act"), action_type="hosting.order.create",
            status=ActionStatus.SUCCEEDED,
            business_object_ids=[order_id],
            outputs={"_purpose": "hosting.order.create",
                     "order_id": order_id, "amount_vnd": amount,
                     "currency": "VND", "order_type": order_type,
                     "plan_id": plan_id, "plan_name": plan_name,
                     "from_plan_id": from_plan_id,
                     "from_plan_name": from_plan_name,
                     "payment_status": "awaiting_payment", "approval_status": "approved" if approval_reason and already else ("pending" if approval_reason else "not_required"),
                     "goal_id": ctx.goal.goal_id if ctx.goal else None,
                     "goal_ids": [ctx.goal.goal_id] if ctx.goal else []},
            receipt_id=receipt_id,
        )
        ctx.store.insert_receipt(receipt_id, action, action_key,
                                 ctx.case_id,
                                 ctx.goal.goal_id if ctx.goal else None,
                                 task.task_id)
        return HandlerOutcome("succeeded",
                              result={"_purpose": "hosting.order.create",
                                      "order_id": order_id, "amount_vnd": amount,
                                      "plan_id": plan_id, "plan_name": plan_name,
                                      "from_plan_id": from_plan_id,
                                      "from_plan_name": from_plan_name,
                                      "payment_status": "awaiting_payment",
                                      "approval_status": "approved" if approval_reason and already else ("pending" if approval_reason else "not_required"),
                                      "created": True},
                              receipt_id=receipt_id, action_key=action_key,
                              business_object_ids=[order_id])

    def _hh_site_issue(self, ctx: HandlerContext, task) -> HandlerOutcome:
        """Cấp website cho đơn ĐÃ thanh toán (1 đơn -> 1 website)."""
        svc = self._hosting_of(ctx)
        if svc is None:
            return HandlerOutcome("terminal_failed", error_code="HOSTING_NOT_CONFIGURED")
        order_id = self._hosting_order_for(ctx, "new")
        if order_id is None:
            # Đơn NÂNG GÓI: cũng cấp website (nâng gói website đang có).
            order_id = self._hosting_order_for(ctx, "upgrade")
        if order_id is None:
            return HandlerOutcome("terminal_failed", error_code="NO_ORDER_FOR_ISSUE",
                                  result={"_purpose": "hosting.site.issue",
                                          "error_code": "NO_ORDER_FOR_ISSUE"})
        order = ctx.store.get_order(order_id)
        if order is None:
            return HandlerOutcome("terminal_failed", error_code="ORDER_NOT_FOUND",
                                  result={"_purpose": "hosting.site.issue",
                                          "error_code": "ORDER_NOT_FOUND"})
        order = dict(order)
        if order["status"] != "paid":
            # A04: email nói "đã thanh toán" KHÔNG phải paid event
            return HandlerOutcome("waiting", wait_reason="payment",
                                  wait_detail=f"order {order_id} chưa paid",
                                  result={"_purpose": "hosting.site.issue",
                                          "order_id": order_id,
                                          "status": order["status"]})
        if ctx.customer_id and order["customer_id"] != ctx.customer_id:
            return HandlerOutcome("terminal_failed", error_code="ORDER_WRONG_OWNER",
                                  result={"_purpose": "hosting.site.issue",
                                          "error_code": "ORDER_WRONG_OWNER"})
        # Upgrade paid nhưng vẫn phải có dấu duyệt nghiệp vụ của nhân viên.
        # Thanh toán mô phỏng không tự động làm mutation hosting.
        if order.get("order_type") == "upgrade":
            plan_id = order.get("product_id")
            insts = svc.list_instances(order["customer_id"])
            current = next((i for i in insts if i.get("plan_id") != plan_id), None)
            from_plan_id = current.get("plan_id") if current else None
            appr_args = [order["customer_id"], "upgrade", plan_id,
                         from_plan_id, int(order["amount_vnd"]),
                         "STAFF_UPGRADE_AFTER_PAYMENT"]
            approved = self._approved_approval_for_args(ctx, task, appr_args)
            if not approved:
                return self._request_approval(
                    ctx, task, "STAFF_UPGRADE_AFTER_PAYMENT", appr_args,
                    f"đã thanh toán demo - chờ nhân viên duyệt nâng {plan_id}",
                    {"_purpose": "hosting.site.issue", "order_id": order_id,
                     "plan_id": plan_id, "payment_status": "paid",
                     "approval_status": "pending"})
        action_key = f"hosting.site.issue:{order_id}"
        if ctx.store.find_receipt_by_action_key(action_key) is not None:
            inst = svc.get_instance_by_contract(order_id)
            iid = inst["instance_id"] if inst else None
            return HandlerOutcome("succeeded",
                                  result={"_purpose": "hosting.site.issue",
                                          "instance_id": iid, "created": False},
                                  business_object_ids=[iid] if iid else [])
        out = svc.issue_instance(order_id, ctx.customer_id, ctx.now)
        if not out["ok"]:
            status = ("retry_failed" if out["error_code"] == "ORDER_NOT_PAID"
                      else "terminal_failed")
            return HandlerOutcome(status, error_code=out["error_code"],
                                  result={"_purpose": "hosting.site.issue",
                                          "error_code": out["error_code"]})
        # (17/11) CAP TAI KHOAN QUAN TRI (idempotent, 1 lan): mat khau
        # NGAU NHIENT, luu HASH (khong luu plaintext). Plaintext chi xuat
        # hien MOTEI LAN trong receipt nay -> email ket qua (khong lap lai).
        # (Chuan bao mat cho hoi dong: hash + salt + audit, khac khach
        #  khong trung - secrets.token_urlsafe.)
        from ..business.credentials import CredentialService
        cred_out: Dict[str, Any] = {"credential_id": None,
                                    "credential_password": None,
                                    "credential_email": None}
        if ctx.customer_id:
            cust_email = ctx.store.connect().execute(
                "SELECT email FROM customers WHERE customer_id = ?",
                (ctx.customer_id,)).fetchone()
            email = dict(cust_email)["email"] if cust_email else None
            cred_svc = CredentialService(ctx.store, ctx.clock)
            cred = cred_svc.issue_for_customer(ctx.customer_id, email or "",
                                               actor="system")
            cred_out = {"credential_id": cred.get("credential_id"),
                        "credential_password": cred.get("password"),  # chi co lan dau
                        "credential_email": email}
        receipt_id = new_id("rcp")
        action = ActionResult(
            action_id=new_id("act"), action_type="hosting.site.issue",
            status=ActionStatus.SUCCEEDED,
            business_object_ids=[out["instance_id"]],
            outputs={"_purpose": "hosting.site.issue",
                     "instance_id": out["instance_id"],
                     "order_id": order_id,
                     "plan_id": out.get("plan_id"),
                     "contract_id": out.get("contract_id"),
                     "expires_at": out.get("expires_at"),
                     **cred_out,
                     "goal_id": ctx.goal.goal_id if ctx.goal else None,
                     "goal_ids": [ctx.goal.goal_id] if ctx.goal else []},
            receipt_id=receipt_id,
        )
        ctx.store.insert_receipt(receipt_id, action, action_key,
                                 ctx.case_id,
                                 ctx.goal.goal_id if ctx.goal else None,
                                 task.task_id)
        return HandlerOutcome("succeeded",
                              result={"_purpose": "hosting.site.issue",
                                      "instance_id": out["instance_id"],
                                      "expires_at": out.get("expires_at"),
                                      "credential_id": cred_out.get("credential_id")},
                              receipt_id=receipt_id, action_key=action_key,
                              business_object_ids=[out["instance_id"]])

    # -------------------------------------------- (17/11) tai khoan quan tri
    def _hh_account_change_password(self, ctx: HandlerContext, task) -> HandlerOutcome:
        """Doi mat khau tai khoan quan tri (khach gui email 'doi mat khau').

        - Chi khach DA CO tai khoan (credential; tao khi cap website).
        - Cap mat khau MOI ngau nhient, KHAM BAOI (hash+salt, audit row).
        - Mat khau moi ghi receipt (fact 'credential_new_password') ->
          email ket qua tra 1 lan duy nhat; DB chui luu plaintext.
        - Idempotent theo action_key (1 lan/goal) - khong spam doi lai.
        """
        if ctx.customer_id is None:
            return HandlerOutcome("terminal_failed", error_code="NO_CUSTOMER")
        from ..business.credentials import CredentialService
        svc = CredentialService(ctx.store, ctx.clock)
        cred = svc.get_for_customer(ctx.customer_id)
        goal_id = ctx.goal.goal_id if ctx.goal else None
        # (19/11) Ca 5: khach DA DUNG dich vu ma chua duoc cap tai khoan
        # quan tri (credentials chi duoc tao trong luong mua/cap web) ->
        # CHUONG (issue) duong co, giao mat khau MOI; khong chuo vo nghia
        # "customer_info" (khach da thanh toan roi). Chi chuo khi thuc su
        # thieu thong tin (khong tra duoc customer_id) - duoc noa len tren.
        if cred is None:
            # (19/11) CHỈ auto-issue khi khách THỰC SỰ đã dùng dịch vụ
            # (có instance hosting chưa terminated). Khách chưa có gì ->
            # giữ nhánh chờ thông tin cũ (không cấp tài khoản quản trị
            # cho khách chưa mua).
            has_inst = ctx.store.connect().execute(
                "SELECT 1 FROM site_instances WHERE customer_id=?"
                " AND status IN ('active','down','restarting') LIMIT 1",
                (ctx.customer_id,)).fetchone()
            if has_inst is None:
                return HandlerOutcome("waiting", wait_reason="customer_info",
                                      wait_detail=("tài khoản quản trị chưa được cấp "
                                                   "(mua gói và thanh toán trước)"),
                                      result={"_purpose":
                                              "hosting.account.change_password",
                                              "customer_id": ctx.customer_id})
            key_issue = f"hosting.account.change_password:issue:{ctx.customer_id}"
            if ctx.store.find_receipt_by_action_key(key_issue) is not None:
                # Đã issue trước đó (idempotent) -> đọc lại credential, ko lặp.
                cred = svc.get_for_customer(ctx.customer_id)
                if cred is None:
                    return HandlerOutcome("succeeded",
                                          result={"_purpose":
                                                  "hosting.account.change_password",
                                                  "credential_id": None,
                                                  "created": False})
            else:
                cust = ctx.store.connect().execute(
                    "SELECT email FROM customers WHERE customer_id=?",
                    (ctx.customer_id,)).fetchone()
                iss = svc.issue_for_customer(ctx.customer_id,
                                             (cust["email"] if cust else "") or "",
                                             actor="customer")
                if not iss["ok"]:
                    return HandlerOutcome("terminal_failed",
                                          error_code=iss.get("error_code",
                                                             "ISSUE_FAILED"),
                                          result={"_purpose":
                                                  "hosting.account.change_password",
                                                  "error_code": iss.get("error_code")})
                cred = svc.get_for_customer(ctx.customer_id)
                receipt_id = new_id("rcp")
                action = ActionResult(
                    action_id=new_id("act"),
                    action_type="hosting.account.change_password",
                    status=ActionStatus.SUCCEEDED,
                    business_object_ids=[iss["credential_id"]],
                    outputs={"_purpose": "hosting.account.change_password",
                             "credential_id": iss["credential_id"],
                             "credential_new_password": iss["password"],
                             "credential_email": iss.get("credential_email")
                                                  or (cust["email"] if cust else ""),
                             "issued_new": True,
                             "goal_id": goal_id,
                             "goal_ids": [goal_id] if goal_id else []},
                    receipt_id=receipt_id,
                )
                ctx.store.insert_receipt(receipt_id, action, key_issue,
                                         ctx.case_id, goal_id, task.task_id)
                return HandlerOutcome("succeeded",
                                      result={"_purpose":
                                              "hosting.account.change_password",
                                              "credential_id": iss["credential_id"],
                                              "issued_new": True},
                                      receipt_id=receipt_id,
                                      action_key=key_issue,
                                      business_object_ids=[iss["credential_id"]])
        action_key = f"hosting.account.change_password:{cred['credential_id']}"
        if ctx.store.find_receipt_by_action_key(action_key) is not None:
            return HandlerOutcome("succeeded",
                                  result={"_purpose": "hosting.account.change_password",
                                          "credential_id": cred["credential_id"],
                                          "created": False},
                                  business_object_ids=[cred["credential_id"]])
        rot = svc.rotate_password(cred["credential_id"], actor="customer")
        if not rot["ok"]:
            return HandlerOutcome("terminal_failed",
                                  error_code=rot.get("error_code", "ROTATE_FAILED"),
                                  result={"_purpose": "hosting.account.change_password",
                                          "error_code": rot.get("error_code")})
        receipt_id = new_id("rcp")
        action = ActionResult(
            action_id=new_id("act"),
            action_type="hosting.account.change_password",
            status=ActionStatus.SUCCEEDED,
            business_object_ids=[cred["credential_id"]],
            outputs={"_purpose": "hosting.account.change_password",
                     "credential_id": cred["credential_id"],
                     "credential_new_password": rot["password"],
                     "goal_id": goal_id,
                     "goal_ids": [goal_id] if goal_id else []},
            receipt_id=receipt_id,
        )
        ctx.store.insert_receipt(receipt_id, action, action_key,
                                 ctx.case_id, goal_id, task.task_id)
        return HandlerOutcome("succeeded",
                              result={"_purpose": "hosting.account.change_password",
                                      "credential_id": cred["credential_id"],
                                      "changed": True},
                              receipt_id=receipt_id, action_key=action_key,
                              business_object_ids=[cred["credential_id"]])

    def _hh_account_verify(self, ctx: HandlerContext, task) -> HandlerOutcome:
        """Hau kiem: doc lai DB, xac nhan mat khau MOI (verify hash) +
        audit row cuoi (actor='customer') - khong tin receipt."""
        inst_out = ctx.prior("hosting.account.change_password") or {}
        cred_id = ctx.goal_entity("credential_id") or \
            (ctx.prior("hosting.site.issue") or {}).get("credential_id") or \
            inst_out.get("credential_id")
        if cred_id is None and ctx.customer_id:
            from ..business.credentials import CredentialService
            c = CredentialService(ctx.store, ctx.clock).get_for_customer(ctx.customer_id)
            cred_id = c["credential_id"] if c else None
        if cred_id is None:
            return HandlerOutcome("terminal_failed", error_code="NO_CREDENTIAL",
                                  result={"_purpose": "hosting.account.verify",
                                          "error_code": "NO_CREDENTIAL"})
        from ..business.credentials import CredentialService
        svc = CredentialService(ctx.store, ctx.clock)
        pw = (ctx.prior("hosting.account.change_password") or {}).get(
            "credential_new_password")
        verified = bool(pw) and svc.verify_password(cred_id, pw)
        last_change = svc.store.connect().execute(
            "SELECT actor FROM credential_changes WHERE credential_id = ?"
            " ORDER BY changed_at DESC LIMIT 1", (cred_id,)).fetchone()
        out = {"_purpose": "hosting.account.verify", "credential_id": cred_id,
               "verdict": "SUCCESS" if verified else "FAILED",
               "last_change_actor": last_change["actor"] if last_change else None}
        rid = ctx.record_read(task, "hosting.account.verify", out)
        return HandlerOutcome("succeeded", result=out, receipt_id=rid,
                              business_object_ids=[cred_id])

    def _hosting_order_for(self, ctx: HandlerContext, order_type: str) -> Optional[str]:
        """Tìm order hosting liên quan (ưu tiên receipt của chính goal này)."""
        conn = ctx.store.connect()
        goal_id = ctx.goal.goal_id if ctx.goal else None
        if goal_id:
            row = conn.execute(
                "SELECT outputs FROM action_receipts WHERE goal_id = ?"
                " AND action_type = 'hosting.order.create' AND status = 'succeeded'"
                " ORDER BY created_at DESC LIMIT 1", (goal_id,)
            ).fetchone()
            if row:
                import json
                outputs = json.loads(row["outputs"] or "{}")
                oid = outputs.get("order_id")
                if oid:
                    o = ctx.store.get_order(oid)
                    if o and o["order_type"] == order_type:
                        return oid
        row = conn.execute(
            "SELECT order_id FROM orders WHERE customer_id = ? AND order_type = ?"
            " AND product_id LIKE 'HOST-%' AND status IN ('awaiting_payment','paid')"
            " ORDER BY created_at DESC LIMIT 1", (ctx.customer_id, order_type,)
        ).fetchone()
        return row["order_id"] if row else None


def _budget_from_goal(ctx: HandlerContext) -> Optional[int]:
    """Đọc ràng buộc quoted_price_lte từ conditions/constraints của goal."""
    if ctx.goal is None:
        return None
    for c in list(ctx.goal.conditions or []) + list(ctx.goal.constraints or []):
        if c.startswith("quoted_price_lte="):
            try:
                return int(c.split("=", 1)[1])
            except ValueError:
                return None
    return None
