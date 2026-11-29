"""
Model v2 (tài liệu bàn giao §6): message / goal / fact / task / event / action /
case / response.

Ranh giới quan trọng được model hoá bằng type, không bằng convention:
- `SourceSpan` bắt buộc cho entity do khách nói (không suy ra từ DB).
- `VerifiedFact` là dữ liệu tra từ DB, có nguồn riêng.
- `ActionResult` là kết quả đã thực thi, có receipt.
- Confidence của model và quyết định của luật là hai trường khác nhau.

Tất cả model dùng Pydantic v2, `extra='forbid'` tại ranh giới đầu vào quan trọng,
và có schema_version.
"""

from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field

SCHEMA_VERSION = "2"


# --------------------------------------------------------------------- enums
class IntentGroup(str, Enum):
    """Nhóm nghiệp vụ. `out_of_scope` là nhãn định tuyến, không phải workflow."""
    ORDER_PURCHASE = "order_purchase"
    TECH_SUPPORT = "tech_support"
    OUT_OF_SCOPE = "out_of_scope"
    UNKNOWN = "unknown"


class TaskState(str, Enum):
    """Trạng thái task (tài liệu §8). SUCCEEDED là bất biến."""
    PENDING = "pending"
    READY = "ready"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    WAITING = "waiting"
    RETRY_SCHEDULED = "retry_scheduled"
    FAILED = "failed"
    SKIPPED = "skipped"
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    OUTCOME_UNKNOWN = "outcome_unknown"


class WaitReason(str, Enum):
    """Lý do chờ - mỗi lý do là một trạng thái riêng biệt."""
    CUSTOMER_INFO = "customer_info"
    IDENTITY = "identity"
    PAYMENT = "payment"
    APPROVAL = "approval"
    DEPENDENCY = "dependency"


class CaseState(str, Enum):
    """Trạng thái case - suy ra từ goal/task, không để LLM gán."""
    PROCESSING = "processing"
    RUNNING = "running"
    WAITING = "waiting"
    COMPLETED = "completed"
    PARTIAL = "partial"
    REJECTED = "rejected"
    FAILED = "failed"
    CANCELLED = "cancelled"


class DeliveryState(str, Enum):
    """Trạng thái gửi email - tách riêng, lỗi Gmail không đổi business receipt."""
    PENDING = "pending"
    SENT = "sent"
    FAILED = "failed"
    UNKNOWN = "unknown"


class ActionStatus(str, Enum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    REJECTED = "rejected"
    SKIPPED = "skipped"
    UNKNOWN = "unknown"


class IdentityStatus(str, Enum):
    VERIFIED = "verified"
    UNVERIFIED = "unverified"
    CHALLENGED = "challenged"
    FAILED = "failed"


class ApprovalDecision(str, Enum):
    APPROVED = "approved"
    REJECTED = "rejected"


# ------------------------------------------------------------------- models
class V2Model(BaseModel):
    """Base: forbid extra field để lỗi typo lộ ra sớm, không bị nuốt."""

    model_config = ConfigDict(extra="forbid", use_enum_values=False)


class InboundMessage(V2Model):
    """Email/ảnh tin đầu vào đã chuẩn hóa, có hash để chống trùng."""
    message_id: str
    provider: str
    external_message_id: str
    external_thread_id: Optional[str] = None
    in_reply_to: Optional[str] = None
    sender: str
    recipients: List[str] = Field(default_factory=list)
    subject: str = ""
    raw_body: str
    normalized_body: str
    received_at: datetime
    content_hash: str
    schema_version: str = SCHEMA_VERSION


class SourceSpan(V2Model):
    """Vị trí chính xác trong normalized_body đã lưu."""
    message_id: str
    field_name: str
    start: int
    end: int
    quote: str


class ExtractedGoal(V2Model):
    """Một mục tiêu được trích từ email. Mỗi goal có entity và span riêng."""
    goal_id: str
    intent: IntentGroup
    requested_action: str
    entities: Dict[str, Any] = Field(default_factory=dict)
    source_spans: List[SourceSpan] = Field(default_factory=list)
    proposed_dependencies: List[str] = Field(default_factory=list)
    conditions: List[str] = Field(default_factory=list)
    constraints: List[str] = Field(default_factory=list)
    uncertainties: List[str] = Field(default_factory=list)


class UnderstandingResult(V2Model):
    """Kết quả Understanding: nhiều goal, không chỉ intents: List[str]."""
    goals: List[ExtractedGoal] = Field(default_factory=list)
    unresolved_fragments: List[str] = Field(default_factory=list)
    provider: str = "fake"
    model: str = "none"
    model_version: Optional[str] = None
    latency_ms: Optional[int] = None
    usage: Dict[str, Any] = Field(default_factory=dict)
    schema_version: str = SCHEMA_VERSION


class VerifiedFact(V2Model):
    """Fact tra từ DB - nguồn là DB record, không phải câu email."""
    fact_id: str
    subject_id: str
    attribute: str
    value: Any
    source_type: str
    source_ref: Optional[str] = None
    observed_at: Optional[datetime] = None
    policy_version: Optional[str] = None


class VerificationReport(V2Model):
    """Kết quả kiểm chứng cho 1 goal."""
    goal_id: str
    valid_facts: List[VerifiedFact] = Field(default_factory=list)
    missing_fields: List[str] = Field(default_factory=list)
    conflicts: List[str] = Field(default_factory=list)
    policy_violations: List[str] = Field(default_factory=list)
    identity_status: IdentityStatus = IdentityStatus.UNVERIFIED
    recommended_disposition: str = "proceed"
    schema_version: str = SCHEMA_VERSION


class ActionResult(V2Model):
    """Kết quả thực thi công cụ nghiệp vụ. Có receipt - đây là bằng chứng."""
    action_id: str
    action_type: str
    status: ActionStatus
    business_object_ids: List[str] = Field(default_factory=list)
    outputs: Dict[str, Any] = Field(default_factory=dict)
    error_code: Optional[str] = None
    retryable: bool = False
    receipt_id: Optional[str] = None
    schema_version: str = SCHEMA_VERSION


class WorkflowTask(V2Model):
    """Một nhiệm vụ trong plan."""
    task_id: str
    goal_id: str
    handler: str
    arguments: Dict[str, Any] = Field(default_factory=dict)
    depends_on: List[str] = Field(default_factory=list)
    condition: Optional[str] = None
    state: TaskState = TaskState.PENDING
    wait_reason: Optional[WaitReason] = None
    attempts: int = 0
    next_attempt_at: Optional[datetime] = None
    result_ref: Optional[str] = None
    version: int = 1
    wait_detail: Optional[str] = None
    schema_version: str = SCHEMA_VERSION


class WorkflowPlan(V2Model):
    """Plan đã compile, có version để approval gắn đúng revision."""
    case_id: str
    revision: int = 1
    goals: List[ExtractedGoal] = Field(default_factory=list)
    tasks: List[WorkflowTask] = Field(default_factory=list)
    template_version: str = "pdfdesk-workflows-v1"
    policy_version: str = "pdfdesk-policy-v1"
    kb_snapshot: Optional[str] = None
    created_at: Optional[datetime] = None
    schema_version: str = SCHEMA_VERSION


class DomainEvent(V2Model):
    """Sự kiện miền (payment, identity, approval...). Ghi TRƯỚC khi xử lý."""
    event_id: str
    source: str
    external_event_id: str
    type: str
    case_id: Optional[str] = None
    object_correlation: Dict[str, str] = Field(default_factory=dict)
    actor: Optional[str] = None
    occurred_at: datetime
    payload: Dict[str, Any] = Field(default_factory=dict)
    processed_at: Optional[datetime] = None
    schema_version: str = SCHEMA_VERSION


class Approval(V2Model):
    """Approval gắn với revision + arguments_hash (approval cũ không hợp args mới)."""
    approval_id: str
    task_id: str
    plan_revision: int
    arguments_hash: str
    policy_version: str
    decision: Optional[ApprovalDecision] = None
    actor: Optional[str] = None
    expires_at: Optional[datetime] = None
    decided_at: Optional[datetime] = None
    schema_version: str = SCHEMA_VERSION


class GoalOutcome(V2Model):
    """Kết quả hiển thị cho 1 goal trong CaseView."""
    goal_id: str
    intent: IntentGroup
    status: str
    summary: str = ""
    requires_customer_action: bool = False
    receipts: List[str] = Field(default_factory=list)


class CaseView(V2Model):
    """Trạng thái case đầy đủ để client đọc."""
    case_id: str
    processing_state: CaseState
    goal_outcomes: List[GoalOutcome] = Field(default_factory=list)
    tasks: List[WorkflowTask] = Field(default_factory=list)
    waits: List[Dict[str, Any]] = Field(default_factory=list)
    business_results: List[ActionResult] = Field(default_factory=list)
    delivery_state: DeliveryState = DeliveryState.PENDING
    plan_revision: int = 0
    created_at: Optional[datetime] = None
    updated_at: Optional[datetime] = None
    schema_version: str = SCHEMA_VERSION


class ResponseItem(V2Model):
    """Một mục trong phản hồi, gắn với goal và các fact đã dùng."""
    goal_id: str
    status: str
    text: str
    fact_refs: List[str] = Field(default_factory=list)


class ResponseDraft(V2Model):
    """Bản nháp phản hồi email, chưa kiểm chứng grounding."""
    subject: str
    greeting: str
    items: List[ResponseItem] = Field(default_factory=list)
    next_steps: List[str] = Field(default_factory=list)
    closing: str
    fallback_used: bool = False
    schema_version: str = SCHEMA_VERSION
