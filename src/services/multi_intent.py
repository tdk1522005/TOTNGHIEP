"""
P3 - Tách email nhiều mục (multi-intent) + hợp nhất state.

BỐI CẢNH (vì sao cần P3):
- Tuần 1-10 hệ thống giả định 1 email = 1 ý định = 1 goal = 1 plan.
- Thực tế khách gửi email kiểu: "Website tôi không chạy. Tiện thể cho tôi
  hỏi giá gói Pro và bảo hành ra sao?" -> 3 mục (2 cần hành động + 1 câu
  hỏi). Nếu router cũ chỉ trả 1 intent, hệ thống bỏ sót 2 mục kia, hoặc
  chạy nhầm workflow.
- P3 tách email thành N đoạn (chunk theo ý), mỗi đoạn 1 intent -> N goal,
  và compiler đã hỗ trợ N plan/case (`compile_outcome`) nên KHÔNG cần sửa
  engine.

NGUYÊN TẮC:
1. **Tách đoạn theo ý, không theo dòng.** Một email có thể nhiều dòng
   nhưng 1 ý ("website A và website B đều lỗi" = 1 sự cố).
2. **Mỗi đoạn -> đúng 1 intent.** Dùng lại `classify_by_rules` (đã kiểm
   chứng) -> không lặp lại logic từ khoá, và giữ được tính tái lập.
3. **Đoạn không ra intent -> `unknown` + needs_clarification**, KHÔNG đoán.
4. **Hợp nhất state**: các đoạn cùng intent + cùng đối tượng -> GỘP 1 goal
   (tránh tạo 3 task restart cho 1 sự cố). Đoạn khác intent -> tách goal.
5. **Câu hỏi thông tin** (`inquiry`) là goal RIÊNG với requested_action
   "inquiry" -> compiler map sang hosting_order_v1 nhánh tư vấn (không ghi
   dữ liệu), KHÔNG gộp với goal hành động.

TÍNH TÁI LẬP: không random, không mạng, thuần quy tắc.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ..models.v2 import ExtractedGoal, IntentGroup
from .intent_router import RoutedIntent, classify_by_rules, has_out_of_scope_signal
from .email_entities import SITE_HOST_RE, _DOMAIN_RE, mentioned_plan_ids

# Dấu hiệu CÂU HỎI TƯ VẤN -> goal inquiry (không ghi dữ liệu).
_INQUIRY_MARKERS = [
    "cho hỏi", "cho toi hoi", "cho tôi hỏi", "cho toi hoi", "hỏi thêm",
    "hoi them", "tư vấn", "tu van", "báo giá", "bao gia", "giá bao nhiêu",
    "gia bao nhieu", "bao nhiêu tiền", "có những gói", "co nhung goi",
    "so sánh", "so sanh", "cho mình hỏi", "cho minh hoi",
    "hỏi giá", "hoi gia", "hỏi mức giá", "hỏi về", "muốn hỏi", "mong được tư vấn",
]

# Dấu hiệu HÀNH ĐỘNG MUA/GIA HẠN mạnh -> câu đó KHÔNG phải inquiry,
# dù có chứa từ "hỏi"/"giá" (vd "hỏi giá gói để mua" -> vẫn là mua).
# Cần "mua" + hành động cụ thể, KHÔNG chỉ "giá".
_STRONG_ACTION_MARKERS = [
    "đặt hàng", "dat hang", "mua gói", "mua goi", "mua hosting", "mua website",
    "mua vps", "đăng ký", "dang ky", "gia hạn", "gia han", "gia hạn dịch vụ",
    "tôi muốn mua", "toi muon mua", "đăng ký dịch vụ", "thanh toán gói",
]

# Dấu hiệu một đoạn là việc MỚI (bắt đầu ý mới) trong cùng email.
_SEGMENT_BREAK = [
    "tiện thể", "tien the", "ngoài ra", "ngoai ra", "thêm nữa", "them nua",
    "và cho tôi hỏi", "va cho toi hoi", "cho tôi hỏi", "cho toi hoi",
    "một vấn đề nữa", "mot van de nua", "another", "p.s.", "ps:",
    # "và ..." mở đầu ý mới - CHỈ khi "và" đi kèm ý hành động/ý hỏi cụ thể,
    # không phải "và" nối liên tiếp trong cùng 1 câu.
    "và tôi muốn", "va toi muon", "và tôi cần", "va toi can",
    "và cho hỏi", "va cho hoi", "và xin", "va xin",
]

# Câu ngắn (<= 6 từ) trong email hỗ trợ = phần nhắc nhở, KHÔNG phải ý mới.
_SHORT_SENTENCE_MAX_WORDS = 6


@dataclass
class Segment:
    """Một đoạn ý trong email + kết quả phân loại."""
    text: str
    intent: IntentGroup
    confidence: float = 0.0
    source: str = "rules"
    needs_clarification: bool = False
    is_inquiry: bool = False
    routed: Optional[RoutedIntent] = None

    def as_record(self) -> Dict[str, Any]:
        return {
            "text": self.text,
            "intent": self.intent.value,
            "confidence": self.confidence,
            "source": self.source,
            "needs_clarification": self.needs_clarification,
            "is_inquiry": self.is_inquiry,
        }


@dataclass
class MultiIntentResult:
    """Kết quả tách multi-intent."""
    segments: List[Segment] = field(default_factory=list)
    intents: List[str] = field(default_factory=list)
    needs_clarification: bool = False

    def as_record(self) -> Dict[str, Any]:
        return {
            "intents": self.intents,
            "segments": [s.as_record() for s in self.segments],
            "needs_clarification": self.needs_clarification,
        }


# --------------------------------------------------------------- tách đoạn
def split_email_segments(text: str) -> List[str]:
    """Tách email thành các đoạn ý.

    Cách làm:
    1. Tách theo dấu phẩy câu / xuống dòng -> câu.
    2. Gộp câu thành đoạn: câu sau bắt đầu bằng dấu hiệu "ý mới" HOẶC câu
       trước đã kết thúc một ý rõ ràng (có dấu kết + intent khác).
    3. Câu quá ngắn và không có từ khoá -> gộp vào đoạn trước (nhắc nhở).
    """
    if not text or not text.strip():
        return []
    # 1) tách câu
    raw = re.split(r"(?<=[.!?])\s+|\n+", text)
    sentences = [s.strip() for s in raw if s and s.strip()]
    if not sentences:
        return []

    segments: List[List[str]] = []
    current: List[str] = []
    for sent in sentences:
        low = sent.lower()
        starts_new = any(low.startswith(m) or m in low for m in _SEGMENT_BREAK)
        # câu ngắn không có dấu hiệu nghiệp vụ -> coi là phần nhắc của đoạn trước
        words = sent.split()
        is_short = len(words) <= _SHORT_SENTENCE_MAX_WORDS
        has_signal = _has_intent_signal(low)

        if current and (starts_new or (is_short and not has_signal)):
            segments.append(current)
            current = [sent]
        else:
            current.append(sent)
    if current:
        segments.append(current)

    return [" ".join(s).strip() for s in segments if " ".join(s).strip()]


def _has_intent_signal(low: str) -> bool:
    """Câu có từ khoá nghiệp vụ không (dùng classifier thật để quyết)."""
    r = classify_by_rules(low)
    return r.intent is not IntentGroup.UNKNOWN


def is_inquiry(text: str) -> bool:
    """Câu chỉ HỎI TƯ VẤN (giá/chính sách/bảo hành) -> không ghi dữ liệu.

    Không phải cứ có "giá"/"hỏi" là inquiry: "bảo hành hết hạn, tôi muốn
    gia hạn" là HÀNH ĐỘNG, không phải câu hỏi. Vì vậy câu có dấu hiệu hành
    động mạnh (mua / đặt hàng / gia hạn / đăng ký) thì KHÔNG inquiry."""
    low = text.lower()
    if any(m in low for m in _STRONG_ACTION_MARKERS):
        return False
    if any(m in low for m in _INQUIRY_MARKERS):
        return True
    # câu hỏi tư vấn cụ thể: "bảo hành bao lâu?" / "chính sách thế nào?"
    if "?" in text:
        return any(k in low for k in ("bao hanh", "bảo hành", "chinh sach",
                                      "chính sách", "giá", "gia", "bao nhieu",
                                      "bao nhiêu"))
    return False


# ------------------------------------------------------ phân loại đoạn
_PRICE_EVIDENCE = re.compile(r"\b(?:giá|gia|chi phí|chi phi|bao nhiêu|bao nhieu)\b", re.I)
_PLAN_EVIDENCE = re.compile(r"\b(?:gói|goi|hosting|vps)\b", re.I)
_NEGATED_INQUIRY = re.compile(r"\b(?:không|khong|đừng|dung|chưa|chua)\s+"
                              r"(?:cần|can|muốn|muon|hỏi|hoi|báo|bao|tư vấn|tu van)\b", re.I)
_PRICE_CLAUSE_BREAK = re.compile(
    r"(?<=[.!?])\s+|[;,]+|(?:\r?\n[ \t]*){2,}|\s+(?:và|va)\s+"
    r"|\r?\n(?=[ \t]*(?:(?:[-*•]|\d+[.)])[ \t]+|(?:ngoài ra|ngoai ra|tiện thể|tien the)\b))",
    re.I,
)

_STATUS_CHECK = re.compile(r"\b(?:kiem tra|check|xac nhan|cho biet)\b")
_SITE_STATUS = re.compile(
    r"\b(?:website|web|trang|ten mien|trang thai|tinh trang|hoat dong|truy cap|online|offline)\b"
)
_STATUS_QUESTION = re.compile(
    r"\b(?:ra sao|the nao|sao roi|on khong|chay khong|hoat dong khong|vao duoc khong|"
    r"truy cap duoc khong|co online khong)\b"
)
_NEGATED_STATUS_CHECK = re.compile(
    r"\b(?:dung|khong|khoi)\s+(?:(?:can|muon|phai)\s+)?(?:kiem tra|check|xac nhan)\b"
)


def site_check_evidence(body: str) -> Optional[Tuple[Optional[str], bool]]:
    """Return a unique hostname and whether the current body explicitly asks for a check."""
    hosts = {host.lower() for host in SITE_HOST_RE.findall(body)}
    text = SITE_HOST_RE.sub(" ", body).lower().replace("đ", "d")
    text = " ".join("".join(c for c in unicodedata.normalize("NFD", text)
                            if not unicodedata.combining(c)).split())
    if _NEGATED_STATUS_CHECK.search(text):
        return None
    explicit = bool(_STATUS_CHECK.search(text) and (hosts or _SITE_STATUS.search(text)))
    if not explicit and not (hosts and _STATUS_QUESTION.search(text)):
        return None
    return next(iter(hosts)) if len(hosts) == 1 else None, explicit


def explicit_price_inquiry(body: str) -> Optional[Tuple[str, str]]:
    """Find a single plan with explicit price-question evidence in the current body."""
    candidates = {}
    for fragment in _PRICE_CLAUSE_BREAK.split(body):
        # Gmail text/plain can wrap a sentence. Keep the original excerpt for
        # removal from the support goal, and use normalized whitespace for matching.
        clause = " ".join(fragment.split())
        if (not _PRICE_EVIDENCE.search(clause) or not _PLAN_EVIDENCE.search(clause)
                or not is_inquiry(clause) or _NEGATED_INQUIRY.search(clause)):
            continue
        plans = mentioned_plan_ids(clause)
        if len(plans) != 1:
            return None
        candidates[plans[0]] = fragment.strip()
    return next(iter(candidates.items())) if len(candidates) == 1 else None


def separate_order_request(body: str) -> str:
    """Keep commercial requests that are separate from a manual-service request."""
    order_clauses = []
    for fragment in _PRICE_CLAUSE_BREAK.split(body):
        clause = " ".join(fragment.split())
        if (not has_out_of_scope_signal(clause) and not _NEGATED_INQUIRY.search(clause)
                and (any(marker in clause.lower() for marker in _STRONG_ACTION_MARKERS)
                     or (_PLAN_EVIDENCE.search(clause) and is_inquiry(clause)))):
            order_clauses.append(fragment.strip())
    return "\n\n".join(order_clauses)


def classify_segments(text: str) -> MultiIntentResult:
    """Tách + phân loại từng đoạn bằng rules (tất định, offline)."""
    segs = split_email_segments(text)
    result = MultiIntentResult()
    for raw in segs:
        low = raw.lower()
        inquiry = is_inquiry(raw)
        routed = classify_by_rules(raw)
        # Câu hỏi thông tin: intent = order_purchase (nhánh tư vấn) nhưng đánh
        # dấu is_inquiry để KHÔNG ghi dữ liệu, và KHÔNG gộp với goal hành động.
        if inquiry and routed.intent is IntentGroup.UNKNOWN:
            routed = RoutedIntent(intent=IntentGroup.ORDER_PURCHASE,
                                  source="rules", confidence=0.5)
        inquiry = inquiry and routed.intent is IntentGroup.ORDER_PURCHASE
        # P7d (10/11): intent rõ (tech_support) nhưng đoạn KHÔNG nêu được
        # đối tượng (không có tên miền/domain) -> thiếu entity -> phải hỏi
        # lại khách (SOP v2 bước 1: chờ thông tin, KHÔNG đoán instance).
        # Trước P7d: chỉ unknown mới cần hỏi -> email thiếu tên miền được
        # nhận đúng intent nhưng "im lặng" thiếu thông tin (regression
        # clarify_ok khi thêm keyword 'trục trặc').
        need_clarify = routed.needs_clarification
        if (not need_clarify
                and routed.intent is IntentGroup.TECH_SUPPORT
                and not _DOMAIN_RE.search(raw)):
            need_clarify = True
        seg = Segment(
            text=raw,
            intent=routed.intent,
            confidence=routed.confidence or 0.0,
            source=routed.source,
            needs_clarification=need_clarify,
            is_inquiry=inquiry,
            routed=routed,
        )
        result.segments.append(seg)
        if routed.intent.value not in result.intents:
            result.intents.append(routed.intent.value)
    result.needs_clarification = any(s.needs_clarification for s in result.segments)
    return result


# ------------------------------------------------------------- hợp nhất
def merge_goals(segments: Sequence[Segment],
                new_id_fn) -> List[ExtractedGoal]:
    """Gộp đoạn thành goal.

    Quy tắc gộp:
    - Cùng intent + cùng loại (inquiry / hành động) + cùng đối tượng
      -> GỘP 1 goal (nhiều lỗi cùng 1 website = 1 sự cố = 1 nhánh xử lý).
    - Khác intent HOẶC khác loại -> tách goal riêng.
    - Đoạn unknown -> goal riêng với requested_action rỗng (cần hỏi khách).

    `new_id_fn(prefix)` sinh id (giữ đúng cách gọi new_id của storage).
    """
    goals: List[ExtractedGoal] = []
    groups: List[Tuple[str, bool, List[Segment]]] = []   # (intent, inquiry, segs)
    for seg in segments:
        key = (seg.intent.value, seg.is_inquiry)
        matched = None
        for g in groups:
            if (g[0], g[1]) == key:
                matched = g
                break
        if matched is None:
            groups.append((key[0], key[1], [seg]))
        else:
            matched[2].append(seg)

    for intent_value, inquiry, segs in groups:
        intent = IntentGroup(intent_value)
        if intent is IntentGroup.UNKNOWN:
            action = ""
        elif intent is IntentGroup.OUT_OF_SCOPE:
            action = "out_of_scope"
        elif inquiry:
            action = "inquiry"
        elif intent is IntentGroup.TECH_SUPPORT:
            action = "support"
        else:
            action = "purchase"
        entities: Dict[str, Any] = {}
        for s in segs:
            entities.setdefault("source_texts", []).append(s.text)
        goals.append(ExtractedGoal(
            goal_id=new_id_fn("g"),
            intent=intent,
            requested_action=action,
            entities=entities,
            uncertainties=(["cần khách làm rõ"] if intent is IntentGroup.UNKNOWN
                           else []),
        ))
    return goals
