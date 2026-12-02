"""
P4 - Email skills (6 mẫu) + constrained drafting + grounding check.

NGUYÊN TẮC (Quyết định lớn mục 2):
- Email trả lời khách được soạn theo SKILL (mẫu markdown) - không phải LLM
  viết tự do.
- **Fact pool CHỈ từ DB/receipts** (giá từ catalog qua order.create, chẩn
  đoán từ site.check, order_id từ receipt). LỜI KHÁCH không phải fact:
  khách nói "web đầy dung lượng" mà DB ghi 12% thì fact là ALREADY_ACTIVE.
- 2 loại câu trong skill:
    S:<fact>  = câu YÊU CẦU BẰNG CHỨNG - chỉ được phát khi fact có mặt.
    U:        = câu CHÚ GIÁC (greeting/closing) - không cần fact.
- **Constrained drafting:** mainline = renderer tất định (điền slot từ
  fact). Arm LLM (Ollama) là tuỳ chọn: LLM trả JSON {sentences:[{text,
  fact_id}]} và phải DỨT ĐIỂM qua grounding check - sai 1 câu là bỏ draft
  LLM, fallback về tất định (định tuyến LLM KHÔNG được quyết định nội dung
  nghiệp vụ -> "LLM đọc, rules quyết").
- **Grounding check (tự động, chặn giao):**
    (1) mọi câu S phải map về >=1 fact (fact_id trong pool);
    (2) mọi CON SỐ trong email phải xuất hiện trong pool (bắt LLM bịa giá);
    (3) skill thiếu fact `required` -> section KHÔNG deliverable.

Module thuần: nhận case view + receipts + fact pool, trả email đã kiểm
grounding. Không gọi mạng, không random (tái lập được, offline).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from ..business.hosting_policy import RESTART_COOLDOWN_HOURS
from .intent_router import out_of_scope_topics

# --------------------------------------------------------------- model
@dataclass
class Skill:
    name: str
    title: str
    required: List[str]                      # fact phải có mới được phát
    sentences: List[Dict[str, str]]          # [{fact, text}] (S) + [{"": text}] (U)
    path: str = ""

    def as_markdown(self) -> str:
        lines = ["---", f"skill: {self.name}", f"title: {self.title}",
                 f"required: [{', '.join(self.required)}]", "---"]
        for s in self.sentences:
            key = s.get("fact", "")
            prefix = f"S:{key}|" if key else "U:|"
            lines.append(f"{prefix}{s['text']}")
        return "\n".join(lines) + "\n"


@dataclass
class DraftSentence:
    text: str
    fact_id: Optional[str] = None            # None = câu chú giác (U)
    skill: str = ""

    def as_record(self) -> Dict[str, str]:
        return {"text": self.text, "fact_id": self.fact_id or "", "skill": self.skill}


@dataclass
class GroundingReport:
    ok: bool
    violations: List[str]                    # lý do cụ thể (để audit)
    numbers_found: List[str] = field(default_factory=list)

    def as_record(self) -> Dict[str, Any]:
        return {"ok": self.ok, "violations": self.violations,
                "numbers_found": self.numbers_found}


# --------------------------------------------------------- load skills
def load_skills(directory: Path) -> Dict[str, Skill]:
    """Parse 6 file markdown trong data/skills/."""
    skills: Dict[str, Skill] = {}
    for p in sorted(Path(directory).glob("*.md")):
        text = p.read_text(encoding="utf-8")
        if not text.startswith("---\n"):
            continue
        # frontmatter = khối giữa 2 dòng '---'; body = phần còn lại
        rest = text[4:]
        head, _, body = rest.partition("\n---\n")
        meta = {}
        for line in head.strip().splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                meta[k.strip()] = v.strip()
        sentences = []
        for line in body.splitlines():
            # (14/11) fact key duoc phep co so (vd uptime_90d) -> [A-Za-z0-9_]*
            m = re.match(r"^(S|U):([A-Za-z_][A-Za-z0-9_]*)?\|(.*)$", line.strip())
            if not m:
                continue
            kind, fact, text = m.groups()
            sentences.append({"fact": fact if kind == "S" else "", "text": text})
        m_req = re.search(r"required:\s*\[([^\]]*)\]", head)
        required = ([x.strip() for x in m_req.group(1).split(",") if x.strip()]
                    if m_req else [])
        skills[meta.get("skill", p.stem)] = Skill(
            name=meta.get("skill", p.stem), title=meta.get("title", ""),
            required=required, sentences=sentences, path=str(p))
    return skills


# --------------------------------------------------------- fact pool
def build_fact_pool(view, receipts: Sequence[Any]) -> Dict[str, Any]:
    """Fact pool CHỈ từ DB/receipts. Mỗi fact: {value, source, claim=True}.

    Không lấy số từ email khách (lời khách chưa phải sự thật).
    """
    pool: Dict[str, Any] = {}
    for r in receipts:
        out = r.outputs or {}
        at = r.action_type
        if at == "hosting.site.check" and r.status == "succeeded":
            if out.get("diagnosis"):
                pool["diagnosis"] = out["diagnosis"]
            if out.get("instance_id"):
                pool["instance_id"] = out["instance_id"]
            # (14/11) SO THAT tu DB (de email tra loi 'co so' - khong bia):
            # moi so trong email phai co trong 1 fact -> grounding check OK.
            inst = out.get("instance") or {}
            inst_status = (out.get("status") or inst.get("status"))
            if inst_status:
                pool["observed_status"] = inst_status
            if out.get("plan_name"):
                pool["plan_name"] = out["plan_name"]
            if inst.get("uptime_90d_pct") is not None:
                pool["uptime_90d"] = str(inst["uptime_90d_pct"])
            if out.get("quota_used_pct") is not None:
                pool["quota_used_pct"] = str(out["quota_used_pct"])
            if out.get("quota_limit_mb"):
                pool["quota_limit_gb"] = str(out["quota_limit_mb"] // 1024)
        elif at == "hosting.plan.lookup" and r.status == "succeeded":
            cat = out.get("catalog")
            if cat:
                pool["plan_catalog"] = ", ".join(
                    f"{p.get('name')} ({p.get('price_vnd'):,}đ/tháng)"
                    if isinstance(p, dict) else str(p)
                    for p in cat)
        elif at == "hosting.order.create" and r.status == "succeeded":
            if out.get("order_id"):
                pool["order_id"] = out["order_id"]
            if out.get("amount_vnd") is not None:
                pool["amount_vnd"] = out["amount_vnd"]
            if out.get("plan_name"):
                pool["plan_name"] = out["plan_name"]
        elif at == "hosting.site.issue" and r.status == "succeeded":
            # (17/11) mat khau CAP LAN DAU (plaintext chi xuat hien 1 lan,
            # trong email ket qua - DB chui luu hash). None khi idempotent.
            if out.get("credential_password"):
                pool["credential_password"] = out["credential_password"]
            if out.get("credential_email"):
                pool["credential_email"] = out["credential_email"]
            if out.get("instance_id"):
                pool.setdefault("instance_id", out["instance_id"])
        elif at in ("hosting.account.change_password",) and r.status == "succeeded":
            if out.get("credential_new_password"):
                pool["credential_new_password"] = out["credential_new_password"]
            if out.get("credential_id"):
                pool["credential_id"] = out["credential_id"]
        elif at == "hosting.postcondition.verify" and r.status == "succeeded":
            if out.get("verdict"):
                pool["postcondition_verdict"] = out["verdict"]
            if out.get("observed_status"):
                pool["observed_status"] = out["observed_status"]
            if out.get("diagnosis"):
                pool["postcondition_diagnosis"] = out["diagnosis"]
    # (27/11) Thang luoc khach: nhan hoat dong cua website tu fact (khong
    # in enum ky thuat 'active'/'down' cho khach). Uu tien observed_status
    # (hau kiem/check), neu khong co thi lay tu instance.status.
    if "observed_status" in pool:
        _STATE_VI = {"active": "đang hoạt động bình thường",
                     "down": "không hoạt động",
                     "restarting": "đang khởi động lại",
                     "restarting_sla": "đang khởi động lại"}
        pool["site_state_label"] = _STATE_VI.get(
            pool["observed_status"], pool["observed_status"])
    for r in receipts:
        if r.status == "failed" and getattr(r, "error_code", None):
            pool["error_code"] = r.error_code
            break
    # Khong de enum status lo ra ngoai email; skill chi dung label tieng Viet.
    # các WAIT cụ thể (khách cần làm gì) - từ view.waits, chỉ loại CÓ HÁN
    for w in view.waits:
        reason = w.get("wait_reason")
        detail = (w.get("detail") or "").strip()
        if reason in ("customer_info", "approval") and detail:
            # Cùng schema skill dùng wait_detail cho cả 2 cửa chờ; giữ thêm
            # alias approval để trace/future skill có thể phân biệt nếu cần.
            pool.setdefault("wait_detail", detail)
            if reason == "approval":
                pool.setdefault("wait_detail_approval", detail)
    # (15/11 V2) Kế hoạch từng bước: SẼ LÀM GÌ - suy ra từ PLAN (compiler),
    # KHÔNG phải trạng thái chạy (báo cáo trạng thái dùng verdict/wait).
    # Static theo case -> fact có giá trị DUY NHẤT -> grounding ổn định.
    step_desc = {
        "hosting.site.check": "kiểm tra trạng thái website",
        "hosting.service.restart": "khởi động lại dịch vụ (chờ cửa sổ SLA)",
        "hosting.backup.take": "tạo bản sao lưu",
        "hosting.backup.select": "chọn bản sao cần khôi phục",
        "hosting.backup.restore": "khôi phục dữ liệu từ bản sao lưu (cần duyệt)",
        "hosting.order.create": "tạo đơn nâng/mua gói",
        "hosting.site.issue": "cấp website sau thanh toán",
        "hosting.postcondition.verify": "kiểm chứng hậu điều kiện (xác nhận trạng thái thật)",
        "hosting.plan.lookup": "tra giá gói từ catalog",
    }
    # Topological order from task dependencies (created_at is not reliable:
    # the compiler creates the whole plan at once, so timestamps can tie).
    tasks = list(view.tasks)
    by_id = {t.task_id: t for t in tasks}
    ordered = []
    remaining = set(by_id)
    while remaining:
        ready = [t for t in tasks if t.task_id in remaining
                 and not any(dep in remaining for dep in (t.depends_on or []))]
        if not ready:
            ordered.extend(by_id[k] for k in remaining)
            break
        ordered.extend(ready)
        remaining.difference_update(t.task_id for t in ready)
    seen = set()
    steps = []
    for t in ordered:
        purpose = (t.arguments or {}).get("purpose") or t.handler
        desc = step_desc.get(t.handler, t.handler)
        # merge 2 site.check trùng thành 1 "kiểm tra / kiểm tra lại"
        key = t.handler
        if key in seen:
            desc = "kiểm tra lại trạng thái website"
        else:
            seen.add(key)
        steps.append(f"{len(steps) + 1}. {desc}")
    if steps:
        pool["plan_steps"] = "\n".join(steps)
    # (19/11) action_trace: TRUY VET quy trinh da THUC HIEN (theo thu cu
    # task), de email 'result' noi duoc "he thong da lam gi" - khong phai
    # lap lai ke hoach (plan_steps) nhu email 'reply'.
    trace = []
    for t in view.tasks:
        if t.state not in ("succeeded", "waiting", "failed", "rejected", "skipped"):
            continue
        purpose = (t.arguments or {}).get("purpose") or t.handler
        desc = step_desc.get(t.handler, t.handler)
        st = {"succeeded": "done", "waiting": "cho", "failed": "loi",
              "rejected": "tu choi"}.get(t.state, t.state)
        trace.append(f"{desc} [{st}]")
    if trace:
        pool["action_trace"] = " -> ".join(trace)
    for k, v in pool.items():
        pool[k] = {"value": v, "source": "receipt" if k != "plan_steps" else "plan",
                   "claim": True}
    return pool


# --------------------------------------------------- chọn skill / goal
def select_skill_for_goal(goal_status: str, waits_for_goal: Sequence[Dict],
                          has_order: bool, has_check: bool,
                          has_password: bool = False,
                          email_kind: str = "reply") -> str:
    """Chọn đúng 1 skill cho 1 goal (luật ưu tiên, tất định):
    rejected(oot) -> oot; chờ duyệt -> waiting_approval; chờ khách ->
    waiting_info; có lỗi kỹ thuật -> partial_failure; có đơn mới ->
    order_reply; đã kiểm tra website -> support_reply; còn lại -> oot
    (thà nói ít, không bịa).

    (19/11) email_kind='result' (email KET QUA sau khi case xong): goal
    thành công -> 'result_summary' (truy vết QUÁ TRÌNH ĐÃ LÀM, không lặp
    lại 'kế hoạch sẽ làm' như support_reply) -> khách thấy rõ hệ thống
    ĐÃ ĐIỀU PHỐI: kiểm tra -> khởi động -> kiểm chứng, không phải chatbot."""
    if goal_status == "rejected":
        return "oot"
    if goal_status == "failed":
        return "partial_failure"
    reasons = {w.get("wait_reason") for w in waits_for_goal}
    if "approval" in reasons:
        return "waiting_approval"
    if "customer_info" in reasons:
        return "waiting_info"
    if email_kind == "result" and goal_status in ("succeeded", "completed"):
        # (19/11) Email kết quả: truy vết quá trình (fact action_trace),
        # phân biệt rõ với email phản hồi ban đầu (kế hoạch).
        return "result_summary"
    if has_password:
        # (17/11) goal "doi mat khau" -> skill rieng (tra mat khau MOI)
        return "password_changed"
    if has_order:
        if goal_status in ("succeeded", "completed"):
            return "access_granted"   # (17/11) mua xong -> cap truy cap + mat khau
        return "order_reply"
    if has_check:
        return "support_reply"
    return "oot"


# -------------------------------------------------- drafting (template)
def draft_section(skill: Skill, facts: Dict[str, Any]) -> List[DraftSentence]:
    """Renderer tất định: phát câu S chỉ khi fact có; câu U luôn phát.
    Slot {fact} điền từ pool (không có fact -> bỏ câu S, không bịa)."""
    out: List[DraftSentence] = []
    for s in skill.sentences:
        fact_key = s.get("fact", "")
        if fact_key:
            if fact_key not in facts:
                continue                      # KHÔNG phát câu thiếu bằng chứng
            value = facts[fact_key]["value"]
            text = s["text"].replace("{" + fact_key + "}", str(value))
            out.append(DraftSentence(text=text, fact_id=fact_key, skill=skill.name))
        else:
            out.append(DraftSentence(text=s["text"], fact_id=None, skill=skill.name))
    return out


# --------------------------------------------------------- grounding
_NUM_RE = re.compile(r"\d[\d.,]*")
# (27/11) BAT MROI ngoac {} chua dien - khong chi {identifier}: LLM arm
# (qwen) co the tra ve "{fact_id: diagnosis}" hoac slot chua theu ->
# phai reject + fallback template (khong giao placeholder cho khach).
_UNRESOLVED_SLOT_RE = re.compile(r"\{[^{}]{0,120}\}")


def grounding_check(sentences: Sequence[DraftSentence],
                    facts: Dict[str, Any]) -> GroundingReport:
    """3 lớp chặn (mục 2 Quyết định lớn: 'mọi câu phải map về >=1 fact'):
      1. câu S (fact_id khác rỗng) mà fact_id KHÔNG trong pool -> vi phạm.
      2. mọi CON SỐ trong email phải xuất hiện (chuẩn hoá) trong 1 fact nào
         đó của pool -> bắt bịa giá/bịa mốc.
      3. câu S mà value của fact nó claim KHÔNG khớp text (slot điền sai)
         -> vi phạm (không để LLM tự 'làm tròn').
    """
    violations: List[str] = []
    fact_values = {k: str(v["value"]) for k, v in facts.items()}
    numbers_found: List[str] = []

    allowed_numbers: set = set()
    for v in fact_values.values():
        for m in _NUM_RE.finditer(v):
            allowed_numbers.add(_norm_num(m.group()))
            allowed_numbers.add(m.group())

    all_text = " ".join(s.text for s in sentences)
    unresolved = _UNRESOLVED_SLOT_RE.findall(all_text)
    if unresolved:
        violations.append(
            "slot chua dien trong email: " + ", ".join(sorted(set(unresolved))))
    for m in _NUM_RE.finditer(all_text):
        n = m.group()
        numbers_found.append(n)
        if _norm_num(n) not in allowed_numbers and n not in allowed_numbers:
            violations.append(f"số {n!r} không có trong fact pool (nguy cơ bịa)")

    for s in sentences:
        if s.fact_id:
            if s.fact_id not in facts:
                violations.append(f"câu claim {s.fact_id!r} nhưng fact thiếu")
                continue
            v = str(facts[s.fact_id]["value"])
            # chữ số trong value bắt buộc có mặt trong câu (slot đúng)
            nums_in_fact = set()
            for m2 in _NUM_RE.finditer(v):
                nums_in_fact.add(_norm_num(m2.group()))
            if nums_in_fact:
                present = set()
                for m3 in _NUM_RE.finditer(s.text):
                    present.add(_norm_num(m3.group()))
                if not (nums_in_fact & present):
                    violations.append(
                        f"câu claim {s.fact_id!r} (value={v!r}) không khớp số trong câu")
    return GroundingReport(ok=not violations, violations=violations,
                           numbers_found=numbers_found)


def _norm_num(n: str) -> str:
    """Chuẩn hoá số để so khớp: '300,000' và '300000' -> cùng 1 giá trị."""
    return n.replace(",", "").replace(".", "").strip()


# ------------------------------------------------------ LLM arm (chọn)
_PROTECTED_DRAFT_COURTESIES = {
    "oot": (
        "Cảm ơn Quý khách đã liên hệ với chúng tôi.",
        "Nếu cần bổ sung thông tin, Quý khách có thể phản hồi email này.",
    ),
    "waiting_info": (
        "Cảm ơn Quý khách đã liên hệ với đội ngũ hỗ trợ.",
        "Quý khách có thể bổ sung thông tin bằng cách trả lời email này.",
    ),
    "restore_status": (
        "Cảm ơn Quý khách đã liên hệ với đội ngũ hỗ trợ.",
        "Chúng tôi xin gửi Quý khách thông tin cập nhật về yêu cầu khôi phục.",
        "Nếu cần trao đổi thêm, Quý khách có thể phản hồi email này.",
    ),
    "plan_inquiry": (
        "Cảm ơn Quý khách đã quan tâm đến gói hosting.",
        "Chúng tôi xin gửi Quý khách thông tin về gói hosting được hỏi.",
        "Nếu cần tư vấn thêm về gói dịch vụ, Quý khách có thể phản hồi email này.",
    ),
    "support_active": (
        "Cảm ơn Quý khách đã gửi yêu cầu kiểm tra website.",
        "Chúng tôi xin gửi Quý khách kết quả kiểm tra website.",
        "Nếu gặp khó khăn khi truy cập, Quý khách có thể phản hồi email này.",
    ),
    "support_check": (
        "Cảm ơn Quý khách đã gửi yêu cầu kiểm tra website.",
        "Chúng tôi xin gửi Quý khách kết quả kiểm tra website.",
        "Nếu cần hỗ trợ thêm, Quý khách có thể phản hồi email này.",
    ),
    "support_restart": (
        "Cảm ơn Quý khách đã thông báo sự cố.",
        "Chúng tôi xin cập nhật tình trạng website của Quý khách.",
        "Cảm ơn Quý khách đã kiên nhẫn chờ đợi.",
    ),
}


def llm_draft_section(skill: Skill, facts: Dict[str, Any], llm,
                      model: str = "qwen2.5:3b") -> Dict[str, Any]:
    """Arm LLM: gọi LLM viết section theo skill + fact, trả JSON có kiểu.

    Schema trả về (response_schema): {sentences: [{text, fact_id}]}.
    fact_id = "" với câu chú giác. LLM KHÔNG được phát câu S với fact_id
    vắng trong pool (grounding_check sẽ bắt - đây là chốt chặn, không tin
    LLM tự khai).

    Trả dict: {ok, sentences|reason}. Nếu LLM lỗi -> ok=False (fallback).
    """
    fact_lines = "\n".join(
        f"- {k} = {facts[k]['value']} (nguồn: {facts[k]['source']})"
        for k in facts)
    allowed = [s.get("fact", "") for s in skill.sentences if s.get("fact")]
    system = (
        "Bạn là bộ phận trả lời khách hàng. Bạn CHỈ viết các câu được cho "
        "phép trong skill, CHỈ dùng các fact có trong danh sách. "
        "Cấm thêm giá, hạn, cam kết không có trong fact. "
        "Khi viết, thay {fact_id} bằng GIÁ TRỊ thật của fact trong danh "
        "liệt; CẤM để lại {fact_id} dạng chữ (slot chưa điền) trong text; "
        "nếu fact không có giá trị, BỎ QUÊN câu đó (không viết). "
        "Câu ngắn gọn, tự nhiên như chăm sóc khách hàng; không mô tả "
        "danh sách task, action_trace, SLA, receipt hay quy trình nội bộ. "
        "Chỉ nêu kết quả có ích cho khách và bước khách cần làm tiếp theo. "
        "Không lặp ý. Trả về JSON "
        'đúng schema {"sentences":[{"text": "...", "fact_id": "..."}]}. '
        'Câu không cần fact để fact_id = "".'
    )
    user = (
        f"SKILL: {skill.title}\n"
        "Các câu có thể dùng (điền trị số fact vào {fact_id}):\n"
        + "\n".join(f"- {s['text']}" for s in skill.sentences)
        + f"\n\nFACTS (duy nhất nguồn cho phép):\n{fact_lines or '(trống)'}\n"
        f"\nViết email ngắn, giọng lịch sự, tiếng Việt. fact_id hợp lệ: "
        f"{allowed + ['']}."
    )
    response_schema = {
        "type": "object",
        "properties": {
            "sentences": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {"text": {"type": "string"},
                                   "fact_id": {"type": "string"}},
                    "required": ["text", "fact_id"],
                },
            },
        },
        "required": ["sentences"],
    }
    allowed_courtesies = _PROTECTED_DRAFT_COURTESIES.get(skill.name)
    if allowed_courtesies:
        system = (
            "Bạn soạn nội dung email hỗ trợ bằng tiếng Việt. Dựa vào dữ kiện đã xác minh, "
            "chọn câu dẫn hoặc câu kết phù hợp trong các câu được cung cấp. Trả JSON với "
            "courtesy là nguyên văn câu đã chọn và position là before hoặc after. "
            "Hệ thống sẽ chèn thông tin nghiệp vụ nguyên văn từ biên nhận."
        )
        user = f"{fact_lines}\n\n" + "\n".join(allowed_courtesies)
        response_schema = {
            "type": "object",
            "properties": {
                "courtesy": {"type": "string", "enum": list(allowed_courtesies)},
                "position": {"type": "string", "enum": ["before", "after"]},
            },
            "required": ["courtesy", "position"],
        }
    try:
        res = llm.generate_structured(
            messages=[{"role": "system", "content": system},
                      {"role": "user", "content": user}],
            response_schema=response_schema,
            request_id="p4-draft",
        )
        if res.typed_error:
            return {"ok": False, "reason": f"llm_error:{res.typed_error}"}
        if allowed_courtesies:
            parsed = res.parsed_data or {}
            courtesy, position = parsed.get("courtesy"), parsed.get("position")
            if courtesy not in allowed_courtesies or position not in ("before", "after"):
                return {"ok": False, "reason": f"llm_invalid_{skill.name}_draft"}
            grounded_lines = draft_section(skill, facts)
            courtesy_line = DraftSentence(courtesy, skill=skill.name)
            lines = ([courtesy_line, *grounded_lines] if position == "before"
                     else [*grounded_lines, courtesy_line])
            return {"ok": True, "sentences": lines, "raw": parsed}
        sents = res.parsed_data.get("sentences", []) if res.parsed_data else []
        out = []
        for it in sents:
            out.append(DraftSentence(text=str(it.get("text", "")).strip(),
                                     fact_id=it.get("fact_id") or None,
                                     skill=skill.name))
        # Provider hợp lệ nhưng trả 0 câu (vd FakeProvider) -> KHÔNG dùng
        # section rỗng "llm"; fallback template (không giao email trống
        # hoặc email thiếu nội dung vì arm LLM không phát câu nào).
        if not out:
            return {"ok": False, "reason": "llm_empty:0_sentences"}
        return {"ok": True, "sentences": out, "raw": res.parsed_data}
    except Exception as e:  # LLM lỗi kỹ thuật -> fallback tất định
        return {"ok": False, "reason": f"llm_exception:{type(e).__name__}"}


# -------------------------------------------------- soạn email hoàn chỉnh
GREETING = "Kính gửi Quý khách,"
CLOSING = "Trân trọng,\nĐội ngũ Hỗ trợ Kỹ thuật"


def compose_email(sections: Sequence[Sequence[DraftSentence]],
                  skill_names: Sequence[str], *, clarification: Sequence[str] = ()) -> str:
    body = [GREETING, ""]
    # BAY (14/11): da bo tag '[skill_name]' - tag noi bo (waiting_info/oot...)
    # KHONG duoc khoi giai thich cho khach. skill_names van dung de doi chieu
    # (trace/grounding), chi khong in ra email nua.
    for skill_name, sents in zip(skill_names, sections):
        if not sents:
            continue
        body.extend(s.text for s in sents)
        body.append("")
    if clarification:
        body.extend(clarification)
        body.append("")
    body.append(CLOSING)
    return "\n".join(body).strip() + "\n"


# ------------------------------------------- orchestrator (email hoàn chỉnh)
PENDING_BOILERPLATE = ("Yêu cầu của quý khách đang được xử lý. "
                       "Chúng tôi sẽ cập nhật kết quả sớm nhất.")


@dataclass
class SectionDraft:
    goal_id: str
    skill: str
    sentences: List[DraftSentence]
    draft_source: str                      # "template" | "llm" | "fallback_from_llm" | "pending"
    grounding: GroundingReport
    deliverable: bool = True
    llm_reject: Optional["GroundingReport"] = None   # lý do arm LLM bị bác (chỉ fallback_from_llm)

    def as_record(self) -> Dict[str, Any]:
        return {
            "goal_id": self.goal_id, "skill": self.skill,
            "draft_source": self.draft_source,
            "deliverable": self.deliverable,
            "grounding": self.grounding.as_record(),
            "llm_reject": self.llm_reject.as_record() if self.llm_reject else None,
            "sentences": [s.as_record() for s in self.sentences],
        }


@dataclass
class EmailDraft:
    case_id: str
    email: str
    sections: List[SectionDraft]
    facts: Dict[str, Any]
    ok: bool                                # True nếu MỌI section có fact claim đều grounded

    def as_record(self) -> Dict[str, Any]:
        return {
            "case_id": self.case_id,
            "ok": self.ok,
            "email": self.email,
            "facts": {k: v["value"] for k, v in self.facts.items()},
            "sections": [s.as_record() for s in self.sections],
        }


def _missing_required(skill: Skill, facts: Dict[str, Any]) -> List[str]:
    return [f for f in skill.required if f not in facts]


def _restore_status(goal, view, receipts) -> Optional[str]:
    tasks = [t for t in view.tasks if t.goal_id == goal.goal_id]
    restore = next((t for t in tasks if t.handler == "hosting.backup.restore"), None)
    if restore is None:
        return None
    related = {r.action_type: (r, r.outputs or {}) for r in receipts
               if (r.outputs or {}).get("goal_id") == goal.goal_id}
    target = related.get("hosting.backup.select", (None, {}))[1]
    if target.get("backup_notice"):
        return target["backup_notice"] + "."
    applied = related.get("hosting.backup.restore", (None, {}))[1]
    verification = related.get("hosting.postcondition.verify", (None, {}))[1]
    site = target.get("domain") or "website của Quý khách"
    backup = target.get("backup_id")
    if backup and restore.wait_reason == "approval":
        version = f" ({target['content_version']})" if target.get("content_version") else ""
        return (f"Yêu cầu khôi phục {site} từ bản sao {backup}{version} đang chờ người có thẩm quyền "
                "phê duyệt. Dữ liệu đang phục vụ được giữ nguyên trong thời gian chờ.")
    if restore.state == "rejected" and (restore.wait_detail or "").startswith("approval"):
        return f"Đề nghị khôi phục {site} đã bị từ chối. Dữ liệu đang phục vụ được giữ nguyên."
    if applied and verification.get("verdict") == "SUCCESS":
        version = f" ({applied['content_version']})" if applied.get("content_version") else ""
        wording = f"Đã khôi phục {site} từ bản sao {applied['backup_id']}{version}."
        if verification.get("content_check"):
            return wording + " Website truy cập được và dữ liệu đang phục vụ khớp với bản sao đã duyệt."
        return wording + " Kết quả ghi nhận trong môi trường mô phỏng."
    if any(t.state == "failed" for t in tasks):
        if applied:
            safety = applied.get("safety_backup_id")
            retained = f" Bản sao an toàn {safety} vẫn được lưu." if safety else ""
            return (f"Đã chạy thao tác khôi phục {site}, nhưng hậu kiểm chưa đạt. "
                    "Đội kỹ thuật cần kiểm tra tiếp." + retained)
        return f"Chưa thể hoàn tất yêu cầu khôi phục {site}. Đội kỹ thuật cần kiểm tra tiếp."
    if applied:
        return f"Thao tác trên {site} đã được ghi nhận trong môi trường mô phỏng."
    return None


def _restart_status(goal, view, receipts, site_check, email_kind) -> Optional[str]:
    restart = next((t for t in view.tasks if t.goal_id == goal.goal_id
                    and t.handler == "hosting.service.restart"), None)
    if restart is None:
        return None
    domain = (site_check.get("instance") or {}).get("domain")
    website = f"website {domain}" if domain else "website của Quý khách"
    if restart.state == "failed" and restart.wait_detail == "RESTART_COOLDOWN_ACTIVE":
        live = (site_check.get("live_check") or {}).get("live")
        if live is True:
            check_status = "Website truy cập được tại thời điểm kiểm tra. "
        elif live is False:
            check_status = "Website không truy cập được tại thời điểm kiểm tra. "
        elif site_check.get("diagnosis") == "ALREADY_ACTIVE":
            check_status = "Website đang hoạt động bình thường theo trạng thái hệ thống. "
        else:
            check_status = "Chúng tôi chưa xác nhận được khả năng truy cập website. "
        return (f"Chúng tôi đã kiểm tra {website}. {check_status}"
                "Chúng tôi chưa thực hiện thêm lần khởi động lại vì giới hạn "
                f"một lần trong {RESTART_COOLDOWN_HOURS} giờ.")

    related = [(r.action_type, r.outputs) for r in receipts
               if r.status == "succeeded" and r.outputs
               and r.outputs.get("goal_id") == goal.goal_id]
    if not any(action == "hosting.service.restart" and (out.get("ssh") or {}).get("ok")
               for action, out in related):
        return None

    if email_kind == "reply" and restart.state == "waiting" and restart.wait_reason == "dependency":
        return (f"Chúng tôi đã gửi lệnh khởi động lại {website}. "
                "Chúng tôi sẽ kiểm tra lại và thông báo khi có kết quả.")
    if email_kind == "result":
        verified = next((out for action, out in related
                         if action == "hosting.postcondition.verify"), {})
        if (restart.state == "succeeded" and verified.get("verdict") == "SUCCESS"
                and (verified.get("live_check") or {}).get("http_status") == 200):
            return (f"Chúng tôi đã khởi động lại {website} và kiểm tra lại. "
                    "Website hiện truy cập được.")
        return (f"Chúng tôi đã gửi lệnh khởi động lại {website}, "
                "nhưng chưa xác nhận được website đã truy cập trở lại.")
    return None


def out_of_scope_facts(request: str = "") -> Dict[str, Any]:
    topics = out_of_scope_topics(request)
    detail = f" về {', '.join(topics)}" if topics else ""
    return {"out_of_scope_notice": {
        "value": f"Yêu cầu{detail} của Quý khách nằm ngoài phạm vi hỗ trợ tự động",
        "source": "customer_request" if topics else "workflow",
        "claim": True,
    }}


def plan_email_response(
    case_id: str,
    goals,                                     # List[ExtractedGoal] đã verify
    view,                                     # CaseView
    receipts: Sequence[Any],
    skills: Dict[str, Skill],
    llm=None,                                 # LLMProvider (arm); None = tất định
    draft_mode: str = "template",             # "template" | "llm"
    email_kind: str = "reply",                # (19/11) 'reply' | 'result'
    *, clarification: Sequence[str] = (),
) -> EmailDraft:
    """Soạn email trả lời khách từ 1 case.

    Mỗi goal -> chọn skill -> draft (template hoặc LLM arm) -> grounding
    check -> nếu LLM vi phạm thì FALLBACK về template (không giao email
    chưa grounded). Section thiếu fact `required` -> pending boilerplate
    (không bịa). Mọi con số/claim phải map về fact (từ DB/receipts).
    """
    pool = build_fact_pool(view, receipts)
    status_by_goal = {g.goal_id: g.status for g in view.goal_outcomes}
    waits_by_goal: Dict[str, List[Dict]] = {}
    for w in view.waits:
        waits_by_goal.setdefault(w.get("goal_id"), []).append(w)
    goal_ids = [g.goal_id for g in goals]

    # fact "có order/chỗ" per goal (từ receipts outputs.goal_ids)
    goal_has: Dict[str, Dict[str, bool]] = {g: {"order": False, "check": False,
                                               "password": False}
                                            for g in goal_ids}
    quote_by_goal = {}
    site_check_by_goal = {}
    for r in receipts:
        gids = (r.outputs or {}).get("goal_ids") or []
        for g in goal_ids:
            if g in gids or (r.outputs or {}).get("goal_id") == g:
                if r.action_type == "hosting.order.create":
                    goal_has[g]["order"] = True
                if r.action_type == "hosting.site.check":
                    goal_has[g]["check"] = True
                    if r.status == "succeeded":
                        site_check_by_goal[g] = r.outputs or {}
                if r.action_type == "hosting.account.change_password":
                    goal_has[g]["password"] = True
                if r.action_type == "hosting.plan.lookup" and r.status == "succeeded":
                    out = r.outputs or {}
                    plans = [out["plan"]] if out.get("plan") else out.get("catalog", [])
                    if plans:
                        quote_by_goal[g] = ", ".join(
                            f"{plan['name']} ({plan['price_vnd']:,} đồng/tháng)" for plan in plans
                        )

    sections: List[SectionDraft] = []
    all_ok = True
    for goal in goals:
        st = status_by_goal.get(goal.goal_id, "pending")
        gwaits = waits_by_goal.get(goal.goal_id, [])
        # goal ngoài phạm vi (rejected) -> oot; goal chưa sinh được task ->
        # xem như oot nhẹ (không bịa kết quả cho goal không có bằng chứng)
        skill_name = select_skill_for_goal(
            st, gwaits, goal_has[goal.goal_id]["order"],
            goal_has[goal.goal_id]["check"],
            has_password=goal_has[goal.goal_id].get("password", False),
            email_kind=email_kind)
        facts = pool
        if skill_name == "waiting_info":
            detail = next((w["detail"].strip() for w in gwaits
                           if w.get("wait_reason") == "customer_info"
                           and (w.get("detail") or "").strip()), None)
            facts = {}
            if detail:
                facts["wait_detail"] = {"value": detail.rstrip("."), "source": "workflow", "claim": True}
            if goal.intent.value == "order_purchase" and "plan_catalog" in pool:
                facts["plan_catalog"] = pool["plan_catalog"]
        restore_status = _restore_status(goal, view, receipts)
        if restore_status and "restore_status" in skills:
            skill_name = "restore_status"
            facts = {"restore_status": {
                "value": restore_status, "source": "workflow", "claim": True,
            }}
        site_check = site_check_by_goal.get(goal.goal_id, {})
        if (goal.requested_action == "site_check" and site_check and "support_check" in skills):
            domain = (site_check.get("instance") or {}).get("domain")
            website = f"website {domain}" if domain else "website của Quý khách"
            live = site_check.get("live_check") or {}
            diagnosis = site_check.get("diagnosis")
            if live.get("live") is True:
                status = "Website truy cập được tại thời điểm kiểm tra."
            elif live.get("live") is False:
                status = "Website không truy cập được tại thời điểm kiểm tra."
            elif diagnosis == "ALREADY_ACTIVE":
                status = f"{website.capitalize() if not domain else 'Website ' + domain} đang hoạt động bình thường theo trạng thái hệ thống."
            elif diagnosis == "DOWN_AFTER_RESTART":
                status = "Hệ thống ghi nhận website đang ngừng hoạt động."
            elif diagnosis == "EXPIRED":
                status = "Hợp đồng hosting hiện không còn hiệu lực."
            else:
                status = "Chúng tôi chưa xác nhận được website có truy cập được hay không."
            facts = {"site_check_status": {
                "value": f"Chúng tôi đã kiểm tra {website}. {status}",
                "source": "receipt", "claim": True,
            }}
            skill_name = "support_check"
        if (skill_name in ("support_reply", "result_summary")
                and "support_active" in skills
                and site_check.get("diagnosis") == "ALREADY_ACTIVE"
                and any(task.goal_id == goal.goal_id and task.handler == "hosting.service.restart"
                        and task.state == "skipped" for task in view.tasks)):
            domain = (site_check.get("instance") or {}).get("domain")
            website = f"Website {domain}" if domain else "Website của Quý khách"
            facts = {"active_website_status": {
                "value": f"{website} đang hoạt động bình thường. Sau khi kiểm tra, chúng tôi thấy chưa cần khởi động lại dịch vụ.",
                "source": "receipt", "claim": True,
            }}
            skill_name = "support_active"
        if (skill_name in ("support_reply", "result_summary", "partial_failure")
                and "support_restart" in skills):
            restart_status = _restart_status(goal, view, receipts, site_check, email_kind)
            if restart_status:
                skill_name = "support_restart"
                facts = {"restart_status": {
                    "value": restart_status, "source": "receipt", "claim": True,
                }}
        if ("inquiry" in goal.requested_action.lower() and goal.goal_id in quote_by_goal
                and "plan_inquiry" in skills):
            skill_name = "plan_inquiry"
            facts = {"plan_quote": {"value": quote_by_goal[goal.goal_id],
                                    "source": "receipt", "claim": True}}
        skill = skills.get(skill_name)
        if skill is None:
            skill_name = "oot"
            skill = skills["oot"]
        if skill_name == "oot":
            request = ("\n".join(goal.entities.get("source_texts", ()))
                       if goal.intent.value == "out_of_scope" else "")
            facts = out_of_scope_facts(request)
        missing = _missing_required(skill, facts)
        if missing:
            # KHÔNG deliver section claim - chỉ pending boilerplate (không bịa)
            secs = [DraftSentence(text=PENDING_BOILERPLATE, fact_id=None,
                                  skill=skill.name)]
            rep = grounding_check(secs, facts)
            sections.append(SectionDraft(goal.goal_id, skill_name, secs,
                                         "pending", rep, deliverable=False))
            continue

        if draft_mode == "llm" and llm is not None:
            got = llm_draft_section(skill, facts, llm)
            if got["ok"]:
                rep = grounding_check(got["sentences"], facts)
                if rep.ok:
                    sections.append(SectionDraft(goal.goal_id, skill_name,
                                                 got["sentences"], "llm", rep))
                    continue
                # LLM vi phạm grounding -> ghi nhận, fallback
                llm_reject = rep
            else:
                llm_reject = GroundingReport(ok=False,
                                             violations=[got["reason"]])
            secs = draft_section(skill, facts)
            rep = grounding_check(secs, facts)
            if not rep.ok:
                all_ok = False
            sections.append(SectionDraft(goal.goal_id, skill_name, secs,
                                         "fallback_from_llm", rep,
                                         llm_reject=llm_reject))
            continue

        # mainline: template tất định
        secs = draft_section(skill, facts)
        rep = grounding_check(secs, facts)
        if not rep.ok:
            all_ok = False
        sections.append(SectionDraft(goal.goal_id, skill_name, secs,
                                     "template", rep))

    email = compose_email([s.sentences for s in sections],
                          [s.skill for s in sections], clarification=clarification)
    return EmailDraft(case_id=case_id, email=email, sections=sections,
                      facts=pool, ok=all_ok)
