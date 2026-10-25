"""
Step 5: Orchestration
Điều phối Input, Understanding, Retrieval và Verification.
"""

import json
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

from ..models.request import (
    ProcessedRequest,
    Request,
    WorkflowState,
    VerificationIssue,
)
from .input_step import InputStep
from .understanding_step import UnderstandingStep
from .retrieval_step import RetrievalStep
from .verification_step import VerificationStep


class OrchestrationStep:
    """Chạy yêu cầu qua các bước và quyết định kết quả xử lý."""

    WORKFLOW_KEY_MAP = {
        "change_payment_address": "change_payment",
        "request_invoice": "request_invoice",
        "renew_contract": "renew_contract",
        "technical_support": "technical_support",
    }

    FIELD_LABELS = {
        "customer_id": "mã khách hàng",
        "contract_id": "mã hợp đồng",
        "bank_name": "tên ngân hàng",
        "new_bank_name": "tên ngân hàng mới",
        "account_number": "số tài khoản",
        "new_account_number": "số tài khoản mới",
        "account_holder": "tên chủ tài khoản",
        "new_account_holder": "tên chủ tài khoản mới",
        "billing_period": "kỳ thanh toán",
        "invoice_type": "loại hóa đơn",
        "renewal_period": "thời hạn gia hạn",
        "service_type": "loại dịch vụ",
        "issue_description": "mô tả vấn đề",
        "tax_id": "mã số thuế",
    }

    def __init__(self):
        self.step_input = InputStep()
        self.step_understanding = UnderstandingStep()
        self.step_retrieval = RetrievalStep()
        self.step_verification = VerificationStep()

        # Tính đường dẫn từ vị trí file để chạy được từ thư mục gốc dự án.
        self.project_root = Path(__file__).resolve().parents[2]
        self.rules = self._load_json(
            self.project_root / "data" / "rules" / "business_rules.json"
        )
        self.sops = self._load_sops()

    @staticmethod
    def _load_json(path: Path) -> Dict:
        if not path.exists():
            return {}
        with path.open("r", encoding="utf-8") as file:
            return json.load(file)

    def _load_sops(self) -> Dict:
        sops = {}
        sops_dir = self.project_root / "data" / "sops"

        if not sops_dir.exists():
            return sops

        for path in sops_dir.glob("*.json"):
            sop = self._load_json(path)
            workflow = sop.get("workflow")
            if workflow:
                sops[workflow] = sop

        return sops

    def process(self, raw_text: str, source: str = "email") -> ProcessedRequest:
        """Delegate full request processing to RequestPipeline."""
        from ..pipeline import RequestPipeline

        return RequestPipeline(orchestration_step=self).run(
            raw_text=raw_text,
            source=source,
        )

    def finalize(self, processed: ProcessedRequest) -> ProcessedRequest:
        """Apply orchestration decisions after the first four steps."""
        processed.state = self._decide_state(processed)
        processed.final_decision = self._generate_decision(processed)
        processed.processed_at = datetime.now()
        return processed

    def _get_approval_rule(self, processed: ProcessedRequest) -> Dict:
        if processed.intent is None:
            return {}

        workflow = processed.intent.type.value
        rule_key = self.WORKFLOW_KEY_MAP.get(workflow, workflow)

        approval_rules = self.rules.get("approval_rules", {})
        return approval_rules.get(rule_key, {})

    def _decide_state(self, processed: ProcessedRequest) -> WorkflowState:
        """Chọn trạng thái dựa trên kết quả xác minh và quy tắc duyệt."""

        verification = processed.verification

        if verification is None or processed.intent is None:
            return WorkflowState.FAILED

        if processed.intent.type.value == "unknown":
            return WorkflowState.FAILED

        errors = [
            issue for issue in verification.issues
            if issue.severity == "error"
        ]
        warnings = [
            issue for issue in verification.issues
            if issue.severity == "warning"
        ]

        # Thông tin AI tự suy diễn cần khách hàng xác nhận.
        uncertain = [
            issue for issue in errors
            if issue.issue_type == "not_in_source"
        ]
        fatal = [
            issue for issue in errors
            if issue.issue_type != "not_in_source"
        ]

        if fatal:
            return WorkflowState.REJECTED

        if uncertain or warnings:
            return WorkflowState.PENDING_APPROVAL

        approval_rule = self._get_approval_rule(processed)

        if approval_rule.get("auto_approve", False):
            return WorkflowState.APPROVED

        return WorkflowState.PENDING_APPROVAL

    def _build_clarification_question(
        self,
        issues: List[VerificationIssue],
    ) -> str:
        """Tạo câu hỏi cố định cho các thông tin còn thiếu hoặc cần xác nhận."""

        fields = []
        for issue in issues:
            if issue.issue_type in ("missing_field", "not_in_source"):
                if issue.field not in fields:
                    fields.append(issue.field)

        if not fields:
            return ""

        labels = [self.FIELD_LABELS.get(field, field) for field in fields]

        if len(labels) == 1:
            return f"Xin vui lòng cung cấp hoặc xác nhận {labels[0]}."

        return (
            "Xin vui lòng cung cấp hoặc xác nhận "
            + ", ".join(labels[:-1])
            + f" và {labels[-1]}."
        )

    def _generate_decision(self, processed: ProcessedRequest) -> str:
        """Tạo thông báo phù hợp với trạng thái cuối."""

        if processed.state == WorkflowState.FAILED:
            return (
                "Hệ thống chưa thể phân loại hoặc xử lý yêu cầu. "
                "Vui lòng mô tả yêu cầu rõ hơn."
            )

        verification = processed.verification
        issues = verification.issues if verification else []

        if processed.state == WorkflowState.REJECTED:
            errors = [
                issue for issue in issues
                if issue.severity == "error"
                and issue.issue_type != "not_in_source"
            ]

            reasons = "\n".join(
                f"{number}. {issue.message}"
                for number, issue in enumerate(errors, start=1)
            )

            return (
                "Rất tiếc, chúng tôi chưa thể xử lý yêu cầu vì:\n"
                f"{reasons}\n"
                "Vui lòng kiểm tra thông tin và gửi lại yêu cầu."
            )

        if processed.state == WorkflowState.PENDING_APPROVAL:
            clarification = self._build_clarification_question(issues)

            if clarification:
                return clarification

            approval_rule = self._get_approval_rule(processed)
            priority = approval_rule.get("priority_level", "normal")

            if approval_rule.get("requires_supervisor", False):
                return (
                    "Yêu cầu đã được tiếp nhận và sẽ được chuyển đến "
                    f"quản lý duyệt. Mức ưu tiên: {priority}."
                )

            return (
                "Yêu cầu đã được tiếp nhận và đang chờ nhân viên xử lý. "
                f"Mức ưu tiên: {priority}."
            )

        if processed.state == WorkflowState.APPROVED:
            workflow = (
                processed.intent.type.value
                if processed.intent
                else ""
            )
            sop = self.sops.get(workflow, {})
            title = sop.get("title", "Yêu cầu của bạn")

            return (
                f"Yêu cầu đã được chấp thuận. {title} "
                "đã được ghi nhận."
            )

        return "Yêu cầu đã được tiếp nhận."
