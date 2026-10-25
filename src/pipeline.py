"""
End-to-end pipeline for Vietnamese business requests.
"""

from typing import Optional

from .models.request import ProcessedRequest, WorkflowState
from .steps.orchestration_step import OrchestrationStep
from .services.audit import AuditLogger


class RequestPipeline:
    """Run Input, Understanding, Retrieval, Verification, and Orchestration."""

    def __init__(
        self,
        orchestration_step: Optional[OrchestrationStep] = None,
    ):
        self.orchestration = orchestration_step or OrchestrationStep()
        self.audit = AuditLogger()

        # Reuse the steps owned by OrchestrationStep.
        self.step_input = self.orchestration.step_input
        self.step_understanding = self.orchestration.step_understanding
        self.step_retrieval = self.orchestration.step_retrieval
        self.step_verification = self.orchestration.step_verification

    def run(
        self,
        raw_text: str,
        source: str = "email",
    ) -> ProcessedRequest:
        """Run one request through all five steps."""

        if not isinstance(raw_text, str) or not raw_text.strip():
            raise ValueError("raw_text must be a non-empty string.")

        # Step 1: normalize and package the incoming request.
        request = self.step_input.process(raw_text, source=source)
        processed = ProcessedRequest(original=request)

        # Step 2: identify the intent and extract entities.
        processed.state = WorkflowState.UNDERSTANDING
        understanding = self.step_understanding.process(request)
        processed.intent = understanding["intent"]
        processed.entities = understanding["entities"]

        # Step 3: retrieve relevant SOP and business evidence.
        processed.evidence = self.step_retrieval.process(
            request,
            intent_type=processed.intent.type.value,
        )

        # Step 4: verify extracted information against rules and data.
        processed.verification = self.step_verification.process(
            request=request,
            intent=processed.intent,
            entities=processed.entities,
            evidence=processed.evidence,
        )

        # Step 5: decide the workflow state and create the final response.
        processed = self.orchestration.finalize(processed)
        self.audit.log_processed_request(processed)
        return processed
