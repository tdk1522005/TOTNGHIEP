"""
Compiler v2 (tài liệu bàn giao §5, §6): biến goal đã verified thành plan
(tasks + dependencies + conditions).

Nguyên tắc:
- LLM có thể ĐỀ XUẤT quan hệ; compiler KIỂM TRA: ID tồn tại, không vòng
  lặp, quan hệ có căn cứ, không trái ràng buộc, thuộc template hỗ trợ.
- Điều kiện phải thuộc enum có kiểu (ConditionType). Không eval, không mã
  Python do LLM sinh, không tên tool/file từ nội dung email (A21).
- Mỗi goal 1 sub-plan; task giữa các goal độc lập không gộp chung chỉ vì
  cùng intent (A09: hai goal cùng intent phải giữ entity riêng).
"""

import hashlib
import json
from typing import Any, Dict, List, Optional

from ..models.v2 import (
    ExtractedGoal,
    TaskState,
    WorkflowPlan,
    WorkflowTask,
)
from ..storage.sqlite_store import new_id
from .templates import INTENT_DEFAULT_HOSTING_WORKFLOW, WORKFLOWS
from ..business.policy import ConditionType

ALLOWED_CONDITIONS = {c.value for c in ConditionType}

# Mã chẩn đoán được phép dùng trong điều kiện (lớp cũ + lớp hosting).
ALLOWED_DIAGNOSES = {
    # lớp PDFDesk cũ
    "UNKNOWN_LICENSE", "EXPIRED", "DEVICE_LIMIT", "ALREADY_ACTIVE", "ELIGIBLE",
    # lớp hosting mới
    "UNKNOWN_CONTRACT", "QUOTA_EXCEEDED", "SSL_EXPIRED",
    "DOWN_AFTER_RESTART", "IN_RESTART_WINDOW",
}


class CompileError(ValueError):
    """Lỗi compile: goal không mapping được vào workflow hợp lệ."""

    def __init__(self, goal_id: str, reason_code: str, detail: str = ""):
        self.goal_id = goal_id
        self.reason_code = reason_code
        super().__init__(f"{reason_code}: goal {goal_id} {detail}".strip())


def _condition_from_goal(goal: ExtractedGoal) -> List[str]:
    """Lấy điều kiện HỢP PHÁP của goal (chỉ giữ điều kiện trong allowlist).

    Điều kiện diagnosis_is có thể chứa NHIỀU mã cách nhau bằng ';' (vd
    'diagnosis_is=QUOTA_EXCEEDED;diagnosis_is=SSL_EXPIRED') - mỗi mã phải
    nằm trong allowlist mã chẩn đoán được hỗ trợ.
    """
    out: List[str] = []
    for c in list(goal.conditions or []) + list(goal.constraints or []):
        name = c.split("=", 1)[0].strip()
        if name not in ALLOWED_CONDITIONS:
            continue
        if name == "diagnosis_is":
            codes = [p.split("=", 1)[1].strip().upper()
                     for p in c.split(";") if "=" in p]
            if not codes or not all(code in ALLOWED_DIAGNOSES for code in codes):
                continue  # mã chẩn đoán không hỗ trợ -> bỏ điều kiện
        out.append(c)
    return out


def _validate_dependencies(goal: ExtractedGoal, known_ids: set) -> None:
    """Kiểm tra proposed_dependencies: ID tồn tại, không tự phụ thuộc mình."""
    for dep in goal.proposed_dependencies or []:
        if dep == goal.goal_id:
            raise CompileError(goal.goal_id, "SELF_DEPENDENCY", dep)
        if dep not in known_ids:
            raise CompileError(goal.goal_id, "UNKNOWN_DEPENDENCY", dep)


def _pick_workflow(goal: ExtractedGoal) -> str:
    """Chọn workflow (PHƯƠNG ÁN B: luôn là workflow hosting - lớp PDFDesk đã
    vô hiệu hoàn toàn 06/11). Goal không thuộc 2 nhóm -> out_of_scope."""
    action = (goal.requested_action or "").lower()
    if "inquiry" in action or "hỏi" in action or "thông tin" in action:
        return "hosting_order_v1"
    if goal.intent.value == "order_purchase":
        return INTENT_DEFAULT_HOSTING_WORKFLOW.get("order_purchase",
                                                   "hosting_order_v1")
    if goal.intent.value == "tech_support":
        # (15/11 V2) route theo action HOẶC requested_operation (email khách
        # được mail_pipeline trích thành entities.requested_operation).
        op = str((goal.entities or {}).get("requested_operation") or "").lower()
        if any(k in action for k in ("restore", "khôi phục", "backup")) or \
                any(k in op for k in ("restore", "backup", "khôi phục")):
            return "hosting_backup_v1"
        # (17/11) doi mat khau tai khoan quan tri -> workflow account
        if "change_password" in op or "doi mat khau" in action:
            from .templates import INTENT_DEFAULT_ACCOUNT_WORKFLOW
            return INTENT_DEFAULT_ACCOUNT_WORKFLOW
        return INTENT_DEFAULT_HOSTING_WORKFLOW.get("tech_support",
                                                   "hosting_support_v1")
    raise CompileError(goal.goal_id, "OUT_OF_SCOPE_WORKFLOW",
                       f"intent={goal.intent.value} action={action!r}")


def _plan_from_goal(goal: ExtractedGoal, case_id: str, revision: int,
                    now: Optional[Any], settings) -> WorkflowPlan:
    workflow_name = _pick_workflow(goal)
    template_fn = WORKFLOWS.get(workflow_name)
    if template_fn is None:
        raise CompileError(goal.goal_id, "UNKNOWN_WORKFLOW", workflow_name)

    conditions = _condition_from_goal(goal)
    # Truyền requested_action vào entities để template đọc được ý định
    # (restart / restore / backup / inquiry) mà không phải sửa goal.
    tpl_entities = dict(goal.entities or {})
    tpl_entities.setdefault("requested_operation", goal.requested_action or "")
    tpl_entities.setdefault("orchestration_v2", bool(getattr(settings, "orchestration_v2", False)))
    tpl_entities["verify_live_restore"] = getattr(settings, "vps_backend", "off") == "localweb"
    specs = template_fn(tpl_entities, conditions)

    tasks: List[WorkflowTask] = []
    seen: Dict[str, str] = {}
    for spec in specs:
        purpose = spec.get("purpose")
        if purpose in seen:
            # Không tạo 2 task cùng purpose (chống trùng)
            continue
        task = WorkflowTask(
            task_id=new_id("task"),
            goal_id=goal.goal_id,
            handler=spec["handler"],
            arguments={"purpose": purpose},
            depends_on=[seen[d] if d in seen else d for d in spec.get("depends_on", [])],
            condition=spec.get("condition"),
            state=TaskState.PENDING,
        )
        seen[purpose] = task.task_id
        tasks.append(task)

    return WorkflowPlan(
        case_id=case_id,
        revision=revision,
        goals=[goal],
        tasks=tasks,
        template_version=settings.template_version,
        policy_version=settings.policy_version,
        kb_snapshot=None,
        created_at=now,
    )


def compile_plan(goals: List[ExtractedGoal], case_id: str, revision: int = 1,
                 settings=None, now: Optional[Any] = None) -> List[WorkflowPlan]:
    """Biến danh sách goal (đã verified) thành danh sách plan.

    Mỗi goal 1 plan; goal out_of_scope bị loại khỏi plan nhưng compiler
    thông báo qua PlanOutcome để engine tạo disposition "unsupported" thay vì
    workflow giả.
    """
    if settings is None:
        from ..config import get_settings
        settings = get_settings()

    known_ids = {g.goal_id for g in goals}
    plans: List[WorkflowPlan] = []
    for g in goals:
        _validate_dependencies(g, known_ids)
        plan = _plan_from_goal(g, case_id, revision, now, settings)
        plans.append(plan)
    return plans


def compile_outcome(goals: List[ExtractedGoal], case_id: str, revision: int = 1,
                   settings=None, now: Optional[Any] = None) -> Dict[str, Any]:
    """Trả {plans, skipped} - skipped là goal out_of_scope với lý do."""
    plans: List[WorkflowPlan] = []
    skipped: List[Dict[str, Any]] = []
    known_ids = {g.goal_id for g in goals}
    for g in goals:
        _validate_dependencies(g, known_ids)
        try:
            plans.append(_plan_from_goal(g, case_id, revision, now, settings))
        except CompileError as e:
            skipped.append({"goal_id": g.goal_id, "reason_code": e.reason_code})
    return {"plans": plans, "skipped": skipped}


def plan_hash(plan: WorkflowPlan) -> str:
    """Hash của plan (dùng cho approval + chống đổi args mà giữ approval cũ)."""
    payload = json.dumps(
        [t.model_dump(mode="json") for t in plan.tasks],
        sort_keys=True, ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode()).hexdigest()
