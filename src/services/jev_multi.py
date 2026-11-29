"""
P8-E5: Nhận diện nhiều ý định bằng Jev, dùng cho đánh giá và rà soát Gmail.

BỐI CẢNH (phát hiện 11/11): Jev dùng `Choice` chỉ trả ĐÚNG 1 nhãn -> trên
7/7 mẫu multi-intent, Jev (3 lần) chỉ trả 1 ý, trong khi rules P3 trả đủ tập.
Đây là GIỚI HẠN CẤU TRÚC của primitive Choice (SDK không có cờ multi-select),
KHÔNG phải hạn chế chất lượng model.

GIẢI PHÁP (mỗi nhánh A và B dùng 1 request):
  A  "noul-per-intent": hỏi N câu NHỊ PHÂN "email có chứa ý <intent> không?"
     -> union các nhãn có noul >= ngưỡng. Độc lập với P3 (không phụ thuộc
     tách đoạn).
  B  "choice-per-segment": P3 tách đoạn (offline, rules) -> mỗi đoạn hỏi
     Choice đơn nhãn -> union nhãn theo đoạn.
  AB "union(A, B)" - nhánh kết hợp.

KỸ THUẬT: `client.system_one(state, {qid: Question, ...})` nhận NHIỀU câu
hỏi trong MỘT request (cùng cơ chế `score_batch` đã dùng) -> 3 intent = 1
request, KHÔNG phải 3. Đây là điểm mấu chốt để E5 còn khả thi về chi phí.

NGUYÊN TẮC GIỮ NGUYÊN:
- Không có key -> available=False + reason (KHÔNG bịa số).
- Trả tập nhãn để đối chiếu với P3. Agent kiểm tra dữ kiện trước khi tạo tác vụ.
- Số đo phải tái lập được: seed cố định, ghi đầy đủ raw answer vào JSON.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .providers import make_jev
from .providers.jev import JevClient, JevResult

# Ngưỡng noul coi là "có ý này" (quy ước P4 grounding: >=0.7 có bằng chứng).
NOUL_THRESHOLD = 0.7

# Mô tả nhị phân cho từng intent: (câu hỏi, mô tả TRUE, mô tả FALSE).
# Mô tả FALSE quan trọng: giảm confirmation bias (hỏi "có ý X không" mà
# không nói rõ điều gì KHÔNG phải X thì model dễ gật "có" cho mọi thứ).
INTENT_PROBES: Dict[str, Tuple[str, str, str]] = {
    "order_purchase": (
        "Email có yêu cầu MUA/ĐĂNG KÝ/NÂNG CẤP dịch vụ hoặc gói "
        "(mua gói, xin báo giá, đăng ký dùng thử, nâng cấp, đổi gói) không?",
        "Email chứa yêu cầu mua, đăng ký, xin báo giá, dùng thử, nâng cấp "
        "hoặc đổi gói dịch vụ.",
        "Email KHÔNG chứa ý mua/nâng cấp/đăng ký; chỉ nêu sự cố kỹ thuật, "
        "hỏi thông tin hợp đồng/pháp lý, hoặc nội dung ngoài phạm vi.",
    ),
    "tech_support": (
        "Email có báo SỰ CỐ KỸ THUẬT với dịch vụ đã dùng (web lỗi, không "
        "vào được, chậm, không hoạt động, chứng chỉ hết hạn, cần hỗ trợ "
        "kỹ thuật, mất dữ liệu) không?",
        "Email báo lỗi/sự cố kỹ thuật với website hoặc dịch vụ đang dùng, "
        "hoặc yêu cầu hỗ trợ kỹ thuật.",
        "Email KHÔNG báo sự cố kỹ thuật; chỉ nói về mua/nâng cấp, hợp đồng "
        "pháp lý, hoặc việc ngoài phạm vi.",
    ),
    "out_of_scope": (
        "Email có yêu cầu NGOÀI PHẠM VI hỗ trợ hosting (hợp đồng pháp lý, "
        "xuất hoá đơn thuế, đổi địa chỉ ngân hàng, thuế, khiếu nại nhân sự, "
        "bảo hiểm, hải quan, việc không liên quan dịch vụ) không?",
        "Email đòi xử lý việc ngoài phạm vi dịch vụ: hợp đồng pháp lý, hoá "
        "đơn thuế, ngân hàng, nhân sự, bảo hiểm, hải quan, hoặc việc không "
        "liên quan.",
        "Email KHÔNG có yêu cầu ngoài phạm vi; chỉ nói về mua/nâng cấp dịch "
        "vụ hoặc sự cố kỹ thuật với dịch vụ đang dùng.",
    ),
}

INTENT_ORDER = ["order_purchase", "tech_support", "out_of_scope"]


@dataclass
class MultiIntentResult:
    """Kết quả 1 nhánh multi-intent của Jev."""
    branch: str                       # "A" | "B" | "AB"
    intents: List[str] = field(default_factory=list)
    available: bool = False
    reason: str = ""
    scores: Dict[str, float] = field(default_factory=dict)   # noul/score mỗi intent
    segments: List[Dict[str, Any]] = field(default_factory=list)
    branch_failures: Dict[str, str] = field(default_factory=dict)
    requests: int = 0
    latency_ms: int = 0
    typed_error: str = ""


class JevMultiArm:
    """Nhận diện tập nhóm ý định bằng Noul, Choice theo đoạn hoặc cả hai."""

    def __init__(self, settings, client: Optional[JevClient] = None,
                 enabled: Optional[bool] = None):
        self.settings = settings
        self.client = client if client is not None else make_jev(settings)
        if enabled is None:
            enabled = bool(getattr(settings, "jev_enabled", True))
        self.enabled = enabled

    # ------------------------------------------------------------ util
    def _available(self) -> Tuple[bool, str]:
        """Giống hệt guard của JevArm (bất biến: thiếu key -> False + reason)."""
        if not self.enabled:
            return False, "jev_disabled"
        if not getattr(self.client, "configured", False):
            return False, "no_api_key"
        return True, ""

    # ------------------------------------------- A: noul per intent (1 req)
    def branch_a_noul(self, text: str, *,
                      request_id: str = "") -> MultiIntentResult:
        """3 câu Noul trong 1 request -> union nhãn >= NOUL_THRESHOLD."""
        res = MultiIntentResult(branch="A")
        ok, reason = self._available()
        if not ok:
            res.reason = reason
            res.typed_error = reason
            return res
        try:
            from typesafe_sdk import Noul
        except ImportError:
            res.reason = res.typed_error = "PKG_MISSING"
            return res

        questions = {}
        for name in INTENT_ORDER:
            q, d_true, d_false = INTENT_PROBES[name]
            questions[name] = Noul(
                instructions=q,
                criteria={"true": d_true, "false": d_false},
            )
        t0 = time.time()
        try:
            resp = self.client._get_client().system_one(
                {"email": text}, questions,
                model=getattr(self.client, "model", None),
                timeout=getattr(self.client, "timeout", None),
            )
        except Exception as e:
            res.reason = f"API:{type(e).__name__}"
            res.typed_error = res.reason
            return res
        res.latency_ms = int((time.time() - t0) * 1000)
        res.requests = 1
        answers = getattr(resp, "answers", None) or {}
        if not isinstance(answers, dict):
            res.reason = res.typed_error = "EMPTY_ANSWER"
            return res
        for name in INTENT_ORDER:
            a = answers.get(name)
            v = getattr(a, "noul", None) if a is not None else None
            if v is None:
                continue
            res.scores[name] = float(v)
        if not res.scores:
            res.reason = res.typed_error = "EMPTY_ANSWER"
            return res
        res.intents = [n for n in INTENT_ORDER
                       if res.scores.get(n, 0.0) >= NOUL_THRESHOLD]
        res.available = True
        return res

    # --------------------------------- B: choice per segment của P3 (1 req)
    def branch_b_segments(self, text: str, *,
                          request_id: str = "") -> MultiIntentResult:
        """P3 tách đoạn (rules, offline) -> Choice 1 nhãn/đoạn (1 request) ->
        union nhãn theo đoạn."""
        res = MultiIntentResult(branch="B")
        ok, reason = self._available()
        if not ok:
            res.reason = reason
            res.typed_error = reason
            return res
        from .multi_intent import split_email_segments   # tách đoạn offline (rules)
        segs = split_email_segments(text)
        if not segs:
            res.reason = "NO_SEGMENTS"
            res.typed_error = res.reason
            return res
        try:
            from typesafe_sdk import Choice
        except ImportError:
            res.reason = res.typed_error = "PKG_MISSING"
            return res
        state = {f"segment_{i}": segment for i, segment in enumerate(segs)}
        questions = {
            key: Choice(
                instructions=f"Chỉ đọc trường {key}. Yêu cầu trong đoạn này thuộc nhóm nghiệp vụ nào?",
                criteria={k: None for k in INTENT_ORDER},
            )
            for key in state
        }
        t0 = time.time()
        try:
            resp = self.client._get_client().system_one(
                state, questions,
                model=getattr(self.client, "model", None),
                timeout=getattr(self.client, "timeout", None),
            )
        except Exception as e:
            res.reason = f"API:{type(e).__name__}"
            res.typed_error = res.reason
            return res
        res.latency_ms = int((time.time() - t0) * 1000)
        res.requests = 1
        answers = getattr(resp, "answers", None) or {}
        if not isinstance(answers, dict):
            res.reason = res.typed_error = "EMPTY_ANSWER"
            return res
        found: List[str] = []
        for key, seg in state.items():
            a = answers.get(key)
            lab = getattr(a, "choice", None) if a is not None else None
            res.segments.append({"segment": seg, "choice": lab})
            if lab and lab in INTENT_ORDER and lab not in found:
                found.append(lab)
        res.intents = found
        res.available = True
        return res

    # ------------------------------------------------------- AB: union
    def branch_ab(self, text: str, *,
                  request_id: str = "") -> MultiIntentResult:
        """Union(A, B): 2 request (A: 3 noul, B: choice theo đoạn)."""
        res = MultiIntentResult(branch="AB")
        a = self.branch_a_noul(text, request_id=request_id)
        b = self.branch_b_segments(text, request_id=request_id)
        res.requests = a.requests + b.requests
        res.latency_ms = a.latency_ms + b.latency_ms
        res.scores = dict(a.scores)
        res.segments = b.segments
        res.branch_failures = {branch.branch: branch.reason for branch in (a, b) if not branch.available}
        if not a.available and not b.available:
            res.reason = a.reason or b.reason
            res.typed_error = res.reason
            return res
        merged: List[str] = []
        for x in list(a.intents) + list(b.intents):
            if x not in merged:
                merged.append(x)
        res.intents = merged
        res.available = True
        return res
