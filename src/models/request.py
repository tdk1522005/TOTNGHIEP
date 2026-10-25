from typing import Optional, List, Dict, Any
from datetime import datetime
from enum import Enum
from pydantic import BaseModel, Field

class IntentType(str, Enum):
    CHANGE_PAYMENT_ADDRESS = "change_payment_address"
    REQUEST_INVOICE = "request_invoice"
    RENEW_CONTRACT = "renew_contract"
    TECHNICAL_SUPPORT = "technical_support"
    UNKNOWN = "unknown"

class CompletenessLevel(str, Enum):
    COMPLETE = "complete"
    PARTIAL = "partial"
    INCOMPLETE = "incomplete"

class Request(BaseModel):
    request_id: str
    source: str
    raw_text: str
    timestamp: datetime
    customer_id: Optional[str] = None
    contract_id: Optional[str] = None

class Entity(BaseModel):
    name: str
    value: str
    confidence: float = Field(ge=0.0, le=1.0)
    source: str = "llm"

class Intent(BaseModel):
    type: IntentType
    confidence: float = Field(ge=0.0, le=1.0)
    reasoning: Optional[str] = None

class Evidence(BaseModel):
    source: str
    content: str
    relevance_score: float
    metadata: Dict[str, Any] = {}

class VerificationIssue(BaseModel):
    field: str
    issue_type: str
    message: str
    severity: str = "warning"

class VerificationResult(BaseModel):
    is_verified: bool
    issues: List[VerificationIssue] = []
    confidence: float = Field(ge=0.0, le=1.0)

class WorkflowState(str, Enum):
    RECEIVED = "received"
    UNDERSTANDING = "understanding"
    VERIFIED = "verified"
    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    REJECTED = "rejected"
    COMPLETED = "complete"
    FAILED = "failed"

class ProcessedRequest(BaseModel):
    original: Request
    intent: Optional[Intent] = None
    entities: List[Entity] = []
    evidence: List[Evidence] = []
    verification: Optional[VerificationResult] = None
    state: WorkflowState = WorkflowState.RECEIVED
    final_decision: Optional[str] = None
    processed_at: Optional[datetime]= None