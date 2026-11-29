"""
Decision arm (P2/P3/P4): Jev (TypeSafe System One) ở những chỗ CÓ Ý NGHĨA.

Jev là **decision model**, không phải model sinh câu. 3 ứng dụng đúng vai trò:

1. **classify_intent** (Choice) — phân loại email vào nhóm nghiệp vụ
   (order_purchase / tech_support / out_of_scope) kèm confidence + phân phối
   xác suất. Trả confidence THẤP -> hệ thống hỏi khách thay vì đoán.
2. **ground_claim** (Noul) — claim có được evidence hỗ trợ không (0..1).
   Đây là lớp kiểm chứng số cho grounding thay vì chỉ so chuỗi.
3. **rerank** (Score) — chấm độ liên quan đoạn KB, dùng để xếp hạng lại
   sau keyword/BM25 (arm so với rerank tất định).

NGUYÊN TẮC (giữ được tính tái lập của mainline):
- Mainline (deterministic) là chuẩn. Jev là **arm thực nghiệm** bật/tắt qua
  config (`DATN_JEV_ENABLED`).
- Không có key -> arm trả trạng thái `available=False` + lý do; KHÔNG mock
  kết quả, KHÔNG âm thầm fallback sang giá trị bịa. Khi chạy E0-E4 mà arm
  không chạy được, phải ghi "jev arm unavailable" chứ không ghi số bịa.
- Jev KHÔNG thay các guard tất định (ownership, payment, policy): chỉ bổ sung
  quyết định mềm, mọi quyết định còn lại vẫn do engine/DB quyết.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

from .providers import make_jev
from .providers.jev import JevClient, JevResult


@dataclass
class Decision:
    """Kết quả một quyết định của arm. Luôn kèm lý do khi không dùng được."""
    available: bool = False
    label: Optional[str] = None
    value: Optional[float] = None
    confidence: Optional[float] = None
    probabilities: Dict[str, float] = field(default_factory=dict)
    scores: Dict[str, float] = field(default_factory=dict)
    model: str = ""
    usage: Dict[str, int] = field(default_factory=dict)
    latency_ms: Optional[int] = None
    reason: str = ""          # lý do không dùng được (nếu available=False)
    typed_error: Optional[str] = None

    def as_record(self) -> Dict[str, Any]:
        """Bản ghi để đưa vào data card / báo cáo thống kê."""
        return {
            "available": self.available,
            "label": self.label,
            "value": self.value,
            "confidence": self.confidence,
            "model": self.model,
            "usage": self.usage,
            "latency_ms": self.latency_ms,
            "reason": self.reason,
            "typed_error": self.typed_error,
        }


# Nhãn nhóm nghiệp vụ (scope v2). Mô tả rõ ràng để Jev phân biệt được.
INTENT_CRITERIA = {
    "order_purchase": "Hỏi về sản phẩm/dịch vụ, giá, bảo hành trước khi mua, "
                      "hoặc muốn đặt/mua hàng, đăng ký dịch vụ.",
    "tech_support": "Sự cố kỹ thuật SAU khi đã mua: giấy phép không hoạt động, "
                    "đăng nhập lỗi, chuyển thiết bị, gia hạn giấy phép đã có, "
                    "hoặc hỏi cách dùng sản phẩm đã sở hữu.",
    "out_of_scope": "Yêu cầu nằm ngoài phạm vi hỗ trợ sản phẩm phần mềm: "
                    "đổi địa chỉ thanh toán, xuất hoá đơn thuế, hợp đồng pháp lý, "
                    "tư vấn tài chính, khiếu nại nhân sự, hoặc việc không liên quan.",
}


class JevArm:
    """Bọc JevClient thành các quyết định dùng được trong pipeline.

    enabled=False -> mọi method trả Decision(available=False, reason=...).
    Không key -> reason='no_api_key'.
    """

    def __init__(self, settings, client: Optional[JevClient] = None,
                 enabled: Optional[bool] = None):
        self.settings = settings
        self.client = client or make_jev(settings)
        if enabled is None:
            enabled = bool(getattr(settings, "jev_enabled", True))
        self.enabled = enabled

    # ------------------------------------------------------------- guard
    def _guard(self) -> Optional[str]:
        """Trả lý do nếu không dùng được, None nếu OK."""
        if not self.enabled:
            return "jev_disabled"
        if not self.client.configured:
            return "no_api_key"
        return None

    def _to_decision(self, res: JevResult, *, reason: Optional[str] = None) -> Decision:
        if not res.ok:
            return Decision(
                available=False,
                reason=reason or res.typed_error or "unknown_error",
                typed_error=res.typed_error,
                model=res.model,
                latency_ms=res.latency_ms,
            )
        return Decision(
            available=True,
            label=res.value if res.kind == "choice" else None,
            value=float(res.value) if res.kind == "noul" else None,
            confidence=res.confidence,
            probabilities=res.probabilities,
            model=res.model,
            usage=res.usage,
            latency_ms=res.latency_ms,
        )

    # ------------------------------------------------- 1) classify intent
    def classify_intent(self, text: str, *,
                        criteria: Optional[Dict[str, str]] = None,
                        request_id: str = "") -> Decision:
        """Phân loại email vào nhóm nghiệp vụ (Choice).

        confidence thấp -> Decision.available=True nhưng confidence < threshold
        (xem `is_confident`) để tầng trên biết phải hỏi khách.
        """
        reason = self._guard()
        if reason:
            return Decision(available=False, reason=reason, model=self.client.model)
        crit = criteria or INTENT_CRITERIA
        res = self.client.choice(
            "Yêu cầu trong email thuộc nhóm nghiệp vụ nào?",
            {"email": text},
            crit,
            request_id=request_id,
        )
        d = self._to_decision(res)
        if d.available:
            d.scores = dict(d.probabilities)
        return d

    # --------------------------------------------------- 2) grounding
    def ground_claim(self, claim: str, evidence: str, *,
                     request_id: str = "") -> Decision:
        """Claim có được evidence hỗ trợ không? (Noul, 0..1).

        - >= 0.7 -> có bằng chứng
        - 0.4..0.7 -> mơ hồ, cần kiểm tra thêm
        - < 0.4  -> không có bằng chứng -> KHÔNG được khẳng định
        """
        reason = self._guard()
        if reason:
            return Decision(available=False, reason=reason, model=self.client.model)
        res = self.client.noul(
            "Câu khẳng định này có được hỗ trợ bởi bằng chứng đã cho không?",
            {"claim": claim, "evidence": evidence},
            request_id=request_id,
        )
        return self._to_decision(res)

    # ------------------------------------------------------ 3) rerank
    def rerank(self, query: str, passages: Sequence[str], *,
               request_id: str = "") -> Decision:
        """Chấm độ liên quan từng đoạn (Score 0..1) để xếp hạng lại.

        Trả scores={index: score}. KHÔNG tự sắp xếp thành danh sách để caller
        giữ quyền quyết định ngưỡng (deterministic rule ở tầng trên).
        """
        reason = self._guard()
        if reason:
            return Decision(available=False, reason=reason, model=self.client.model)
        if not passages:
            return Decision(available=True, scores={}, model=self.client.model)
        # 1 request cho N đoạn (best practice docs: hỏi nhiều câu/lần gọi)
        # RUBRIC 10 MỨC (0..9) - API System One giới hạn criteria <= 10
        # (11 mức -> HTTP 422 'too_long' -> E3 fallback weighted: BUG 10/11).
        items = [{"query": query, "passage": p} for p in passages]
        res = self.client.score_batch(
            "Mức độ liên quan của đoạn văn này với câu hỏi? "
            "(0 = không liên quan, 9 = rất liên quan)",
            items,
            [str(i) for i in range(10)],
            request_id=request_id,
        )
        if not res.ok:
            return self._to_decision(res)
        raw = res.value or {}
        return Decision(available=True,
                        scores={str(k): float(v) for k, v in raw.items()},
                        model=res.model, usage=res.usage,
                        latency_ms=res.latency_ms)

    # ------------------------------------------------------ convenience
    @staticmethod
    def gated_label(dec: "Decision", threshold: float = 0.7) -> Optional[str]:
        """Nhãn CHỈ ĐƯỢC DÙNG khi confidence >= threshold; khác -> None
        (= HỨA KHÔNG ĐOÁN: hệ thống phải hỏi khách, không bịa label).

        Lỗi đã gặp (P7c, 11/11): trên email vô nghĩa 'host nua, hehe',
        Jev Choice vẫn trả label (bịa) với conf 0.06-0.43 (< 0.7). Mọi chỗ
        TIÊU DÙNG nhãn Jev phải qua cổng này (production: intent_router
        rules mù + conf>=0.7; đo P7c: cột jev_gated)."""
        return dec.label if JevArm.is_confident(dec, threshold) else None

    @staticmethod
    def is_confident(dec: Decision, threshold: float = 0.7) -> bool:
        """Đủ tin cậy để hành động tự động? (low confidence -> hỏi khách)"""
        return (dec.available and dec.confidence is not None
                and dec.confidence >= threshold)
