"""Live demo of the end-to-end business request pipeline."""

from src.pipeline import RequestPipeline


DEMO_REQUEST = (
    "Dịch vụ hosting của tôi gặp lỗi trang trắng và không truy cập được. "
    "Mã khách hàng KH-001. "
    "Mô tả vấn đề: website hiển thị trang trắng."
)


def heading(title):
    print("\n" + "=" * 72)
    print(title)
    print("=" * 72)


def trace_method(instance, method_name, title, display_result):
    """Wrap a real method so its returned result is shown during the run."""
    original_method = getattr(instance, method_name)

    def traced_method(*args, **kwargs):
        result = original_method(*args, **kwargs)
        heading(title)
        display_result(result)
        return result

    setattr(instance, method_name, traced_method)


def show_input(request):
    print("request_id:", request.request_id)
    print("source:", request.source)
    print("normalized text:", request.raw_text)
    print("timestamp:", request.timestamp)


def show_understanding(result):
    intent = result["intent"]
    print("intent:", intent.type.value)
    print("intent confidence:", intent.confidence)
    print("completeness:", result.get("completeness"))

    print("entities:")
    if not result["entities"]:
        print("  (none)")
    for entity in result["entities"]:
        print(
            f"  - {entity.name}: {entity.value} "
            f"(confidence={entity.confidence})"
        )


def show_retrieval(evidence_list):
    print("evidence count:", len(evidence_list))
    for index, evidence in enumerate(evidence_list[:3], start=1):
        print(
            f"  {index}. source={evidence.source}, "
            f"score={evidence.relevance_score:.3f}"
        )
        print("     content:", evidence.content)


def show_verification(result):
    print("is_verified:", result.is_verified)
    print("confidence:", result.confidence)
    print("issues:", len(result.issues))

    for issue in result.issues:
        print(
            f"  - [{issue.severity}] {issue.issue_type}, "
            f"field={issue.field}: {issue.message}"
        )


def show_orchestration(processed):
    print("state:", processed.state.value)
    print("final decision:")
    print(processed.final_decision)


def main():
    heading("Pipeline demonstration")
    print("Request:")
    print(DEMO_REQUEST)

    pipeline = RequestPipeline()

    # Display results from the actual methods called by RequestPipeline.run().
    trace_method(
        pipeline.step_input,
        "process",
        "[1/5] Input",
        show_input,
    )
    trace_method(
        pipeline.step_understanding,
        "process",
        "[2/5] Understanding",
        show_understanding,
    )
    trace_method(
        pipeline.step_retrieval,
        "process",
        "[3/5] Retrieval",
        show_retrieval,
    )
    trace_method(
        pipeline.step_verification,
        "process",
        "[4/5] Verification",
        show_verification,
    )
    trace_method(
        pipeline.orchestration,
        "finalize",
        "[5/5] Orchestration",
        show_orchestration,
    )

    original_audit_method = pipeline.audit.log_processed_request

    def traced_audit(processed):
        log_path = original_audit_method(processed)
        heading("[Audit] Logging")
        if log_path:
            print("Audit record written to:", log_path)
        else:
            print("Audit logging is disabled.")
        return log_path

    pipeline.audit.log_processed_request = traced_audit

    result = pipeline.run(
        raw_text=DEMO_REQUEST,
        source="demo",
    )

    workflow = result.intent.type.value if result.intent else None
    sop = pipeline.orchestration.sops.get(workflow, {})

    heading("[SOP tham chiếu] Quy trình nghiệp vụ đầy đủ")
    for sop_step in sop.get("steps", []):
        print(f"Bước {sop_step['step']}: {sop_step['name']}")
        print(f"  {sop_step.get('description', '')}")

    heading("End-to-end result")
    print("request_id:", result.original.request_id)
    print("intent:", result.intent.type.value if result.intent else None)
    print("state:", result.state.value)
    print("evidence count:", len(result.evidence))
    print("verification passed:", result.verification.is_verified)
    print("execution completed: yes")


if __name__ == "__main__":
    main()
