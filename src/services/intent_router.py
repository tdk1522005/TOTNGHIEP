"""
Intent router (scope v2): phân loại email vào nhóm nghiệp vụ + khởi tạo goal.

NGUYÊN TẮC CHẠY (chốt 07/11, sau khi Jev live cho thấy flaky):
- **Rules là đường CHUẨN (mainline, deterministic, offline, reproducible).**
  Label cuối cùng MẶC ĐỊNH là label của rules.
- **Jev chỉ "ra tay" khi rules KHÔNG chắc chắn** (intent=unknown). Khi đó:
    + Jev chạy được + confidence >= 0.7 -> dùng nhãn Jev (source='jev').
    + Ngược lại -> giữ 'unknown' + cần hỏi khách, KHÔNG đoán.
- **Khi rules CHẮC CHẮN mà Jev vẫn được gọi (chạy song song thu thập số
  liệu)**: ghi nhãn Jev vào `jev_label` + `jev_agreement`, nhưng LABEL CUỐI
  CÙNG VẪN LÀ RULES. Tỷ lệ đồng ý rules-Jev là số liệu cho E0-E4.

Lý do (ghi vào luận văn): Jev live 07/11 cho thấy confidence trả về xấp xỉ
hằng (0.92 cho 2 lệnh khác nhau) và cùng email mẫu trả 2 nhãn khác nhau ->
nếu Jev được quyền ghi đè, 2 bug P0 có thể tái phát mà không test nào bắt.

Quy tắc bất di bất dịch (vẫn giữ): Jev KHÔNG quyết định quy trình nghiệp
vụ; nhóm -> template workflow do compiler quyết định. Jev không chạy được
-> GHI LẠI lý do (jev_reason), KHÔNG bịa số.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from ..models.v2 import ExtractedGoal, IntentGroup
from .decisions import Decision, JevArm


# Khoá từ bám theo định nghĩa scope v2 (sau bán = support, trước bán = order).
_ORDER_KEYWORDS = [
    "mua", "đặt hàng", "dat hang", "nâng gói", "nang goi", "đăng ký", "dang ky",
    "giá", "gia", "báo giá", "bao gia", "tư vấn", "tu van", "gói", "goi",
    "hợp đồng mới", "hop dong moi", "mở gói", "đăng ký dịch vụ",
    # lớp hosting (phương án B) - CHỈ từ khoá CHỈ ĐỊNH hành động mua.
    # KHÔNG dùng "website"/"hosting"/"web"/"vps"/"domain" ở đây: chúng xuất
    # hiện trong CẢ email hỗ trợ lẫn email mua -> đếm chúng vào nhóm mua sẽ
    # kéo email "website không hoạt động" sang order_purchase (BUG 06/11).
    "mua hosting", "mua website", "mua vps", "mua gói",
    "thuê hosting", "thue hosting", "thuê website", "thue website",
    "dịch vụ hosting", "dich vu hosting",
    "mở gói", "mo goi",
]
_SUPPORT_KEYWORDS = [
    "không hoạt động", "khong hoat dong",
    "lỗi", "loi", "lỗi website", "loi website",
    "hỗ trợ", "ho tro", "sự cố", "su co", "trục trặc", "tru truc",
    "không vào được", "khong vao duoc",
    "chậm", "cham", "hết hạn", "het han",
    # lớp hosting (phương án B)
    "restart", "khởi động", "khoi dong", "web down", "website down",
    "không chạy", "khong chay", "khôi phục", "khophuc", "sao lưu", "sao luu",
    "backup", "khôi phục dữ liệu", "khop hu", "dưới", "dung lượng", "dung luong",
    "ssl", "chứng chỉ", "chung chi",
    # (11/11) tu ngu khach thuong dung (khong trong danh sach truoc):
    # (17/11) quan tri tai khoan (sau ban = support): doi mat khau
    "đổi mật khẩu", "doi mat khau", "mật khẩu", "mat khau",
    "đổi pass", "doi pass", "đổi password", "doi password",
    "change password",
    "bị sập", "bi sap", "sập", "sap", "rơi", "roi", "trục trặc",
    "không mở được", "khong mo duoc", "không truy cập được",
    "khong truy cap duoc", "không vào được", "khong vao duoc",
    "mất web", "mat web", "web không", "web khong",
        # từ khoá chỉ định SỰ CỐ (mạnh hơn "website"/"hosting" trung tính)
    "không hoạt động", "khong hoat dong", "web down", "lỗi", "loi",
    "hỗ trợ", "ho tro", "sự cố", "su co", "trục trặc", "tru truc",
    "chậm", "cham",
    "restart", "khôi phục", "sao lưu", "backup", "dung lượng", "ssl",
]
_OUT_OF_SCOPE_TOPICS = [
    ("thay đổi địa chỉ", ("đổi địa chỉ", "doi dia chi", "thanh toán địa chỉ")),
    ("hóa đơn", ("hoá đơn", "hoa don", "hóa đơn")),
    ("thuế", ("thuế", "thue")),
    ("pháp lý", ("hợp đồng pháp lý", "hop dong phap ly", "pháp chế", "phap che",
                  "thừa phát lại", "thua phat lai")),
    ("nhân sự", ("nhân sự", "nhan su")),
    ("tiền lương", ("lương", "luong")),
    ("khiếu nại", ("khiếu nại nhà cung cấp", "khiếu nại", "khiieu nai")),
    ("bảo hiểm", ("bảo hiểm", "bao hiem")),
    ("hải quan", ("hải quan", "hai quan")),
    ("chữ ký số", ("chữ ký số", "chu ky so")),
    ("thay đổi số điện thoại", ("đổi số điện thoại", "doi so dien thoai")),
]
_OUT_OF_SCOPE_KEYWORDS = [keyword for _, keywords in _OUT_OF_SCOPE_TOPICS for keyword in keywords]
_PAST_ORDER_ACTION = re.compile(
    r"\b(?:đã|da)\s+(?:đăng ký|dang ky|gia hạn|gia han|đặt hàng|dat hang|mua|mở gói|mo goi)\b",
    re.I,
)


def has_out_of_scope_signal(text: str) -> bool:
    """Require a textual signal before following up about a model-only outside request."""
    low = text.lower()
    return any(keyword in low for keyword in _OUT_OF_SCOPE_KEYWORDS)


def out_of_scope_topics(text: str) -> List[str]:
    """Name recognized topics using fixed labels and the customer's request."""
    low = " ".join(text.lower().split())
    topics = []
    for topic, keywords in _OUT_OF_SCOPE_TOPICS:
        if any(re.search(rf"(?<!\w){re.escape(keyword)}(?!\w)", low) for keyword in keywords):
            topics.append("hóa đơn VAT" if topic == "hóa đơn" and re.search(r"\bvat\b", low) else topic)
    return topics


@dataclass
class RoutedIntent:
    """Kết quả định tuyến ý định + dấu vết để ghi vào báo cáo."""
    intent: IntentGroup
    source: str                       # 'rules' | 'jev' | 'rules_fallback'
    confidence: Optional[float] = None
    needs_clarification: bool = False
    jev_reason: str = ""              # lý do arm Jev không DÙNG ĐƯỢC (nếu có)
    jev_label: Optional[str] = None  # nhãn Jev trả về (khi Jev chạy được)
    jev_agreement: Optional[bool] = None  # rules và Jev có cùng nhãn không
    probabilities: Dict[str, float] = field(default_factory=dict)

    def as_record(self) -> Dict[str, Any]:
        return {
            "intent": self.intent.value,
            "source": self.source,
            "confidence": self.confidence,
            "needs_clarification": self.needs_clarification,
            "jev_reason": self.jev_reason,
            "jev_label": self.jev_label,
            "jev_agreement": self.jev_agreement,
            "probabilities": self.probabilities,
        }


def classify_by_rules(text: str) -> RoutedIntent:
    """Phân loại tất định bằng khoá từ (mainline, offline)."""
    low = text.lower()
    scores = {
        IntentGroup.ORDER_PURCHASE: sum(low.count(k) for k in _ORDER_KEYWORDS),
        IntentGroup.TECH_SUPPORT: sum(low.count(k) for k in _SUPPORT_KEYWORDS),
        IntentGroup.OUT_OF_SCOPE: sum(low.count(k) for k in _OUT_OF_SCOPE_KEYWORDS),
    }
    # ƯU TIÊN out_of_scope khi TRÙNG điểm (chuyển bộ phận còn hơn là đoán sai
    # nghiệp vụ). BUG 06/11: "đổi địa chỉ thanh toán" đồng thời chạm
    # "thanh toán" (mua) và "đổi địa chỉ" (ngoài phạm vi) -> trước đây điểm
    # bằng nhau, max() chọn order_purchase -> sai.
    # P7a RC1 (10/11): tín hiệu OOT MẠNH (hóa đơn/thuế/nhân sự/bảo hiểm/
    # hải quan/chữ ký số/khiếu nại...) thắng ngay khi không có HÀNH ĐỘNG
    # MUA CỨNG - vì "Tư vấn xuất hóa đơn" chạm cả order (tư vấn/gói) lẫn
    # oot, và "hỗ trợ thủ tục hải quan" chạm cả support.
    best_intent = max(scores.items(), key=lambda kv: kv[1])[0]
    top = scores[best_intent]
    _strong = ("đặt hàng", "dat hang", "mua gói", "mua goi", "nâng gói",
               "nang goi", "đổi sang gói", "doi sang goi",
               "nâng cấu hình", "nang cau hinh", "mở gói", "mo goi",
               "đăng ký", "dang ky", "gia hạn", "gia han")
    outside = scores[IntentGroup.OUT_OF_SCOPE]
    current_request = _PAST_ORDER_ACTION.sub("", low) if outside else low
    if outside and (outside == top or not any(k in current_request for k in _strong)):
        best_intent = IntentGroup.OUT_OF_SCOPE
    elif (scores[IntentGroup.TECH_SUPPORT] > 0
          and scores[IntentGroup.ORDER_PURCHASE] > 0):
        # VỪA có dấu hiệu SỰ CỐ vừa có hành động MUA ("website đầy dung lượng,
        # muốn nâng gói") -> đây là email HỖ TRỢ dẫn tới nhánh nâng gói
        # (workflow hosting_support_v1, nhánh QUOTA_EXCEEDED), KHÔNG phải
        # email mua gói mới (hosting_order_v1). BUG 06/11: trước đây max()
        # chọn order_purchase -> chạy sai workflow (mua gói mới thay vì
        # nâng gói website đang có).
        best_intent = IntentGroup.TECH_SUPPORT
    if scores[best_intent] == 0:
        return RoutedIntent(intent=IntentGroup.UNKNOWN, source="rules",
                            confidence=0.0, needs_clarification=True)
    total = sum(scores.values()) or 1
    return RoutedIntent(intent=best_intent, source="rules",
                        confidence=round(scores[best_intent] / total, 3))


class IntentRouter:
    """Định tuyến ý định: rules (luôn có) + Jev arm (tuỳ chọn)."""

    def __init__(self, settings, arm: Optional[JevArm] = None):
        self.settings = settings
        self.arm = arm if arm is not None else JevArm(settings)

    def route(self, text: str, *, request_id: str = "") -> RoutedIntent:
        """Định tuyến 1 email -> nhóm nghiệp vụ.

        - Jev chạy được + confidence >= threshold -> dùng nhãn Jev (source='jev')
        - Jev chạy được nhưng confidence thấp -> dùng rules, đánh dấu cần hỏi khách
        - Jev không chạy được -> rules (source='rules_fallback', ghi jev_reason)
        """
        # 1) RULES chạy TRƯỚC - luôn chạy, deterministic, offline.
        rules = classify_by_rules(text)
        rules_confident = rules.intent is not IntentGroup.UNKNOWN

        # 2) Gọi Jev (nếu arm khả dụng) - cả khi rules đã chắc, để ghi
        #    nhận đồng ý/bất đồng cho E0-E4.
        dec: Decision = self.arm.classify_intent(text, request_id=request_id)
        if dec.available and dec.label:
            conf = dec.confidence or 0.0
            rules.jev_label = dec.label
            rules.jev_agreement = (dec.label == rules.intent.value)
            rules.probabilities = dec.probabilities
            if rules_confident:
                # RULES CHẮC CHẮN -> label cuối cùng = rules (lựa chọn 07/11).
                # Bất đồng CHỈ được ghi nhận, không đổi label.
                rules.source = "rules"
                return rules
            # RULES MÙ (unknown) -> Jev được quyền ra tay.
            if conf >= 0.7:
                try:
                    intent = IntentGroup(dec.label)
                except ValueError:
                    intent = IntentGroup.UNKNOWN
                return RoutedIntent(intent=intent, source="jev", confidence=conf,
                                    jev_label=dec.label,
                                    jev_agreement=(intent is not IntentGroup.UNKNOWN),
                                    probabilities=dec.probabilities,
                                    needs_clarification=False)
            # Jev cũng không chắc -> giữ unknown, hỏi khách, KHÔNG đoán.
            rules.source = "rules"
            rules.needs_clarification = True
            rules.jev_reason = f"jev_low_confidence:{round(conf, 3)}"
            return rules
        # Jev không khả dụng -> rules là nguồn duy nhất, ghi lý do (không bịa).
        rules.source = "rules" if rules_confident else "rules_fallback"
        rules.jev_reason = dec.reason or "jev_unavailable"
        if not rules_confident:
            rules.needs_clarification = True
        return rules

    def route_to_goal(self, text: str, *, request_id: str = "") -> tuple:
        """Định tuyến + dựng goal tối thiểu để compiler xử lý."""
        from ..storage.sqlite_store import new_id
        routed = self.route(text, request_id=request_id)
        goal = ExtractedGoal(
            goal_id=new_id("g"),
            intent=routed.intent,
            requested_action="support" if routed.intent == IntentGroup.TECH_SUPPORT
            else ("purchase" if routed.intent == IntentGroup.ORDER_PURCHASE else ""),
            entities={},
        )
        return routed, goal
