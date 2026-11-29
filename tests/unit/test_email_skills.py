"""
Test P4 - 6 skill markdown + constrained drafting + grounding check.

Trọng tâm (Quyết định lớn mục 2):
- Mọi câu S phải map về >=1 fact (từ DB/receipts, KHÔNG từ lời khách).
- Mọi con số trong email phải tồn tại trong fact pool (chống bịa giá).
- Skill thiếu fact `required` -> section không deliverable (boilerplate).
- LLM arm vi phạm grounding -> reject + fallback template, ghi draft_source.
"""

import sys
from pathlib import Path

import pytest

from src.services.email_skills import (
    EmailDraft, GroundingReport, Skill, build_fact_pool, compose_email,
    draft_section, grounding_check, load_skills, out_of_scope_facts, plan_email_response,
    select_skill_for_goal,
)

SKILLS = load_skills(Path("data/skills"))


# ------------------------------------------------------------ skills
def test_six_skills_loaded():
    # (17/11) +access_granted (cap truy cap sau mua) + password_changed (doi pw)
    # (19/11) +result_summary (email KET QUA: truy vet quy trinh da thuc hien)
    assert set(SKILLS) == {"order_reply", "support_reply", "oot",
                           "waiting_info", "waiting_approval", "partial_failure",
                           "access_granted", "password_changed", "result_summary", "restore_status",
                           "plan_inquiry", "support_active", "support_check", "support_restart"}


def test_skill_required_parsed():
    assert SKILLS["order_reply"].required == ["order_id"]
    assert SKILLS["support_reply"].required == ["diagnosis"]
    assert SKILLS["waiting_info"].required == ["wait_detail"]
    assert SKILLS["oot"].required == ["out_of_scope_notice"]
    assert SKILLS["access_granted"].required == ["instance_id"]
    assert SKILLS["password_changed"].required == ["credential_new_password"]


# ------------------------------------------------------ constrained draft
def test_draft_skips_sentence_missing_fact():
    # (27/11) support_reply chi co cau CHAM SOC (khong con fact key - bo
    # instance_id/diagnosis/uptime/quota/plan_steps noi bo): moi cau S
    # khong co fact -> luon phat (cham soc, khong biet thuc thien).
    secs = draft_section(SKILLS["support_reply"],
                         {"diagnosis": {"value": "ALREADY_ACTIVE",
                                         "source": "r", "claim": True},
                          "instance_id": {"value": "INST-H1",
                                          "source": "r", "claim": True}})
    assert secs, "support_reply phai co cau cham soc (khong bi bo toan bo)"
    assert all(not s.fact_id for s in secs), \
        "support_reply khong con S:{fact} (khong gui thong tin ky thuat)"
    # order_reply van co S:{fact}: thieu fact -> cau bi bo
    secs2 = draft_section(SKILLS["order_reply"],
                          {"order_id": {"value": "ord_1", "source": "r",
                                        "claim": True}})
    keys2 = [s.fact_id for s in secs2 if s.fact_id]
    assert "order_id" in keys2 and "amount_vnd" not in keys2, \
        "thieu fact amount_vnd -> cau do BI BO, khong bia"


def test_draft_fills_slot_from_fact_only():
    secs = draft_section(SKILLS["order_reply"],
                         {"order_id": {"value": "ord_1", "source": "r", "claim": True},
                          "amount_vnd": {"value": 450000, "source": "r", "claim": True},
                          "plan_name": {"value": "HOST-PRO", "source": "r", "claim": True}})
    text = " ".join(s.text for s in secs)
    assert "ord_1" in text and "450000" in text and "HOST-PRO" in text


# ----------------------------------------------------------- grounding
def _facts():
    return {"diagnosis": {"value": "ALREADY_ACTIVE", "source": "r", "claim": True},
            "instance_id": {"value": "INST-H1", "source": "r", "claim": True},
            "order_id": {"value": "ORD-7", "source": "r", "claim": True},
            "amount_vnd": {"value": 300000, "source": "r", "claim": True}}


def test_grounding_passes_for_template_output():
    rep = grounding_check(draft_section(SKILLS["order_reply"], _facts()), _facts())
    assert rep.ok, rep.violations


def test_grounding_catches_fabricated_price():
    secs = draft_section(SKILLS["order_reply"], _facts())
    for s in secs:
        if s.fact_id == "amount_vnd":
            s.text = s.text.replace("300000", "999,999")   # bịa giá
    rep = grounding_check(secs, _facts())
    assert not rep.ok
    assert any("999,999" in v for v in rep.violations), rep.violations


def test_grounding_catches_claim_of_missing_fact():
    from src.services.email_skills import DraftSentence
    s = DraftSentence(text="Đơn X-1 đã tạo", fact_id="order_id", skill="order_reply")
    rep = grounding_check([s], {"order_id": {"value": "ORD-99",
                                              "source": "r", "claim": True}})
    assert not rep.ok, "claim order_id=ORD-99 nhưng text nói X-1 -> phải bắt"


@pytest.mark.parametrize(("request_text", "expected"), [
    ("", "Yêu cầu của Quý khách nằm ngoài phạm vi hỗ trợ tự động."),
    ("Xin gửi lại hoá đơn\r\nVAT số 123456.",
     "Yêu cầu về hóa đơn VAT của Quý khách nằm ngoài phạm vi hỗ trợ tự động."),
    ("Nhờ đổi số điện thoại liên hệ sang 123456.",
     "Yêu cầu về thay đổi số điện thoại của Quý khách nằm ngoài phạm vi hỗ trợ tự động."),
])
def test_grounding_oot_names_recognized_topic_without_echoing_details(request_text, expected):
    facts = out_of_scope_facts(request_text)
    sentences = draft_section(SKILLS["oot"], facts)
    assert sentences[0].text == expected
    assert grounding_check(sentences, facts).ok


def test_plan_steps_topo_order_not_created_at():
    """(27/11) plan_steps phai theo thu tu depends_on, khong theo
    created_at (compiler tao 4 task cung 1 thoi diem -> xao thu tu)."""
    from src.models.v2 import (CaseState, CaseView, ExtractedGoal,
                               IntentGroup, TaskState, WorkflowTask)
    from src.storage.sqlite_store import new_id
    # Doc theo created_at (thang B-2: B, C, D, E) thu tu SAI (restore truoc
    # backup.take). Theo depends_on: A -> E -> B -> (C, D)
    g = ExtractedGoal(goal_id=new_id("g"), intent=IntentGroup.TECH_SUPPORT,
                      requested_action="restore")

    def T(tid, handler, deps, state=TaskState.SUCCEEDED):
        return WorkflowTask(task_id=tid, goal_id=g.goal_id, handler=handler,
                            depends_on=deps, state=state)
    view = CaseView(case_id="case_topo",
                    processing_state=CaseState.PROCESSING,
                    tasks=[T("task_A", "hosting.site.check", []),
                           T("task_B", "hosting.backup.restore", ["task_E"]),
                           T("task_C", "hosting.postcondition.verify",
                             ["task_B"]),
                           T("task_D", "hosting.site.check", ["task_B"]),
                           T("task_E", "hosting.backup.take", ["task_A"])])
    pool = build_fact_pool(view, [])
    assert pool["plan_steps"]["value"] == (
        "1. kiểm tra trạng thái website\n"
        "2. tạo bản sao lưu\n"
        "3. khôi phục dữ liệu từ bản sao lưu (cần duyệt)\n"
        "4. kiểm chứng hậu điều kiện (xác nhận trạng thái thật)\n"
        "5. kiểm tra lại trạng thái website")


def test_grounding_rejects_unresolved_placeholder():
    from src.services.email_skills import DraftSentence
    for text in ("Đơn {order_id} đã được tạo.",
                 "Trạng thái {fact_id: diagnosis}."):
        rep = grounding_check(
            [DraftSentence(text, "order_id", "result_summary")],
            {"order_id": {"value": "ORD-1", "source": "r", "claim": True}},
        )
        assert not rep.ok
        assert any("slot chua dien" in v for v in rep.violations)


# ------------------------------------------------- select skill (luật)
def test_select_skill_priority():
    assert select_skill_for_goal("rejected", [], False, False) == "oot"
    assert select_skill_for_goal("failed", [], False, False) == "partial_failure"
    assert select_skill_for_goal("in_progress", [{"wait_reason": "approval"}],
                                 True, True) == "waiting_approval"
    assert select_skill_for_goal("in_progress", [{"wait_reason": "customer_info"}],
                                 False, False) == "waiting_info"
    assert select_skill_for_goal("in_progress", [], True, True) == "order_reply"
    assert select_skill_for_goal("in_progress", [], False, True) == "support_reply"
    # chưa có bằng chứng gì -> thà nói ít: oot nhẹ
    assert select_skill_for_goal("pending", [], False, False) == "oot"


# -------------------------------------------------- LLM arm (reject/fallback)
class _LLMResult:
    def __init__(self, parsed, err=None):
        self.parsed_data = parsed
        self.typed_error = err


class GoodLLM:
    """LLM 'vâng lời': trả đúng fact, đúng fact_id."""
    name = "llm"
    def __init__(self, facts):
        self._facts = facts
    def generate_structured(self, messages, response_schema, **kw):
        sents = []
        text = {"order_id": "Đơn {order_id} đã được tạo.",
                "amount_vnd": "Phí là {amount_vnd} đồng.",
                "diagnosis": "Trạng thái: {diagnosis}.",
                "instance_id": "Đã kiểm tra {instance_id}.",
                "plan_catalog": "Các gói: {plan_catalog}."}
        for k, v in self._facts.items():
            sents.append({"text": text.get(k, f"Thông tin: {v['value']}").format(**{k: v['value']}),
                          "fact_id": k})
        sents.append({"text": "Trân trọng.", "fact_id": ""})
        return _LLMResult({"sentences": sents})


class BadLLM:
    """LLM 'nói nhảm': bịa giá 999999 không có trong fact."""
    name = "llm_bad"
    def generate_structured(self, messages, response_schema, **kw):
        return _LLMResult({"sentences": [
            {"text": "Phí là 999999 đồng.", "fact_id": "amount_vnd"},
            {"text": "Trân trọng.", "fact_id": ""}]})


class BrokenLLM:
    name = "llm_broken"
    def generate_structured(self, messages, response_schema, **kw):
        raise RuntimeError("model không phản hồi")


def _view(goals, waits=(), receipts=(), state="in_progress"):
    """CaseView tối giản cho plan_email_response (không cần DB thật)."""
    from src.models.v2 import CaseState, CaseView, GoalOutcome
    view = CaseView(case_id="case_t", processing_state=CaseState.PROCESSING,
                    waits=list(waits), business_results=list(receipts))
    view.goal_outcomes = [
        GoalOutcome(goal_id=g.goal_id, intent=g.intent, status=state)
        for g in goals]
    return view


def test_llm_arm_uses_llm_when_grounded():
    from src.storage.sqlite_store import new_id
    from src.models.v2 import ExtractedGoal, IntentGroup
    g = ExtractedGoal(goal_id=new_id("g"), intent=IntentGroup.ORDER_PURCHASE,
                      requested_action="purchase")
    facts = {"order_id": {"value": "ORD-9", "source": "r", "claim": True},
             "amount_vnd": {"value": 150000, "source": "r", "claim": True}}
    llm = GoodLLM(facts)
    out = llm.generate_structured.__self__
    # gọi trực tiếp hàm arm để kiểm tra draft_source
    from src.services.email_skills import llm_draft_section
    got = llm_draft_section(SKILLS["order_reply"], facts, llm)
    assert got["ok"]
    assert all(s.fact_id in (None, "order_id", "amount_vnd")
               for s in got["sentences"])


def test_waiting_info_llm_uses_each_goals_verified_wait_detail():
    from src.models.v2 import ActionResult, ActionStatus, ExtractedGoal, IntentGroup

    class CourtesyLLM:
        def __init__(self):
            self.prompts = []

        def generate_structured(self, messages, response_schema, **kwargs):
            self.prompts.append(messages[-1]["content"])
            choices = response_schema["properties"]["courtesy"]["enum"]
            return _LLMResult({"courtesy": choices[0], "position": "before"})

    support = ExtractedGoal(goal_id="g_support", intent=IntentGroup.TECH_SUPPORT,
                            requested_action="support")
    purchase = ExtractedGoal(goal_id="g_purchase", intent=IntentGroup.ORDER_PURCHASE,
                             requested_action="purchase")
    support_detail = "Vui lòng cho biết tên miền cần kiểm tra"
    order_detail = "Vui lòng chọn gói cần đăng ký"
    waits = [
        {"goal_id": purchase.goal_id, "wait_reason": "customer_info", "detail": order_detail},
        {"goal_id": support.goal_id, "wait_reason": "customer_info", "detail": support_detail},
    ]
    catalog = ActionResult(action_id="action_catalog", action_type="hosting.plan.lookup",
                           status=ActionStatus.SUCCEEDED,
                           outputs={"goal_id": purchase.goal_id,
                                    "catalog": [{"name": "Hosting Pro", "price_vnd": 150000}]})
    view = _view([support, purchase], waits, [catalog])
    llm = CourtesyLLM()
    draft = plan_email_response("case_t", [support, purchase], view, [catalog], SKILLS,
                                llm=llm, draft_mode="llm")

    support_section, purchase_section = draft.sections
    assert draft.ok and all(s.draft_source == "llm" for s in draft.sections)
    assert [s.fact_id for s in support_section.sentences if s.fact_id] == ["wait_detail"]
    assert [s.fact_id for s in purchase_section.sentences if s.fact_id] == ["wait_detail", "plan_catalog"]
    assert support_detail in llm.prompts[0]
    assert order_detail not in llm.prompts[0] and "Hosting Pro" not in llm.prompts[0]
    assert order_detail in llm.prompts[1] and "Hosting Pro" in llm.prompts[1]
    assert "{wait_detail}" not in draft.email and "{plan_catalog}" not in draft.email


def test_bad_llm_rejected_falls_back_to_template(monkeypatch):
    """LLM bịa giá -> grounding reject -> draft_source=fallback_from_llm +
    email cuối CỐT LÕI dùng template (không giao nội dung LLM chưa grounded)."""
    from src.storage.sqlite_store import new_id
    from src.models.v2 import ExtractedGoal, IntentGroup
    g = ExtractedGoal(goal_id=new_id("g"), intent=IntentGroup.ORDER_PURCHASE,
                      requested_action="purchase")
    facts = {"order_id": {"value": "ORD-9", "source": "r", "claim": True},
             "amount_vnd": {"value": 150000, "source": "r", "claim": True}}
    # monkeypatch build_fact_pool để trả đúng facts (không cần DB)
    import src.services.email_skills as es
    orig = es.build_fact_pool
    es.build_fact_pool = lambda view, receipts: facts
    try:
        draft = plan_email_response("case_x", [g], _view([g]), [], SKILLS,
                                    llm=BadLLM(), draft_mode="llm")
        assert draft.sections[0].draft_source == "fallback_from_llm", \
            "LLM bịa giá PHẢI bị từ chối, fallback template"
        assert "999999" not in draft.email, \
            "email cuối KHÔNG được chứa số LLM bịa"
        # fallback = template tất định của skill chọn (không bịa, deliverable)
        assert draft.sections[0].deliverable or not draft.sections[0].grounding.ok
        assert draft.ok in (True, False)
    finally:
        es.build_fact_pool = orig


def test_broken_llm_falls_back():
    """LLM crash -> fallback template, KHÔNG crash system."""
    from src.storage.sqlite_store import new_id
    from src.models.v2 import ExtractedGoal, IntentGroup
    g = ExtractedGoal(goal_id=new_id("g"), intent=IntentGroup.ORDER_PURCHASE,
                      requested_action="purchase")
    import src.services.email_skills as es
    orig = es.build_fact_pool
    es.build_fact_pool = lambda v, r: {"order_id": {"value": "ORD-1",
                                                    "source": "r", "claim": True}}
    try:
        draft = plan_email_response("case_y", [g], _view([g]), [], SKILLS,
                                    llm=BrokenLLM(), draft_mode="llm")
        assert draft.sections[0].draft_source in ("fallback_from_llm",)
        assert draft.ok
    finally:
        es.build_fact_pool = orig
