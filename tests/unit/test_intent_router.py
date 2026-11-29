"""
Test IntentRouter (scope v2) - OFFLINE, deterministic.

Mainline (rules) phải chạy ĐÚNG không cần mạng; arm Jev chỉ là tuỳ chọn và
khi không khả dụng thì hệ thống vẫn định tuyến được + ghi lý do.
"""

from src.config import Settings
from src.models.v2 import IntentGroup
from src.services.intent_router import IntentRouter, classify_by_rules
from src.services.decisions import Decision, JevArm


class FakeArm(JevArm):
    """Arm giả lập ĐỂ KIỂM THUẬT TOÁN ĐỊNH TUYẾN (không phải kết quả Jev thật).
    Chỉ dùng trong test để chứng minh logic xử lý confidence."""

    def __init__(self, dec: Decision):
        self._dec = dec
        self.settings = Settings()
        self.enabled = True
        self.client = None

    def classify_intent(self, text, *, criteria=None, request_id=""):
        return self._dec


def test_rules_order_purchase():
    r = classify_by_rules("Cho tôi hỏi giá gói Pro và tôi muốn đặt hàng")
    assert r.intent == IntentGroup.ORDER_PURCHASE


def test_rules_tech_support():
    r = classify_by_rules("Tôi đã mua rồi, giấy phép không hoạt động, xin hỗ trợ")
    assert r.intent == IntentGroup.TECH_SUPPORT


def test_rules_out_of_scope():
    r = classify_by_rules("Tôi muốn xuất hóa đơn thuế và đổi địa chỉ thanh toán")
    assert r.intent == IntentGroup.OUT_OF_SCOPE


def test_unknown_when_no_keyword():
    r = classify_by_rules("Xin chào")
    assert r.intent == IntentGroup.UNKNOWN
    assert r.needs_clarification is True

def test_router_rules_mù_jew_confident_mới_dùng_jew():
    """Jev chỉ ra tay khi rules KHÔNG chắc chắn (email không từ khoá)."""
    dec = Decision(available=True, label="tech_support", confidence=0.9,
                   probabilities={"tech_support": 0.9, "order_purchase": 0.1})
    router = IntentRouter(Settings(), arm=FakeArm(dec))
    r = router.route("mọi email")  # rules -> unknown
    assert r.source == "jev"
    assert r.intent == IntentGroup.TECH_SUPPORT
    assert r.needs_clarification is False


def test_router_rules_chắc_mà_jew_bất_đồng_vẫn_làm_rules():
    """LỰA CHỌN 07/11: rules confident mà Jev ghi nhãn khác -> giữ rules.

    Email P0 (nâng gói): rules = tech_support (đã sửa bug), Jev có thể trả
    order_purchase (flaky) -> label PHẢI vẫn là tech_support, chỉ ghi nhận
    bất đồng vào jev_agreement=False.
    """
    dec = Decision(available=True, label="order_purchase", confidence=0.92,
                   probabilities={"order_purchase": 0.95, "tech_support": 0.05})
    router = IntentRouter(Settings(), arm=FakeArm(dec))
    r = router.route("Website của tôi đã đầy dung lượng, "
                     "tôi muốn nâng gói lên HOST-PRO ạ")
    assert r.intent == IntentGroup.TECH_SUPPORT, \
        "Jev không được ghi đè rules đang sửa đúng"
    assert r.source == "rules"
    assert r.jev_label == "order_purchase"
    assert r.jev_agreement is False
    assert r.needs_clarification is False


def test_router_rules_chắc_và_jew_đồng_y_kiệm_nhận():
    dec = Decision(available=True, label="tech_support", confidence=0.9,
                   probabilities={"tech_support": 0.9})
    router = IntentRouter(Settings(), arm=FakeArm(dec))
    r = router.route("Website không hoạt động, giúp tôi restart ạ")
    assert r.intent == IntentGroup.TECH_SUPPORT
    assert r.source == "rules"
    assert r.jev_agreement is True


def test_router_jew_low_confidence_rules_cũng_mù_thì_hỏi_khách():
    """Jev conf thấp + rules mù -> KHÔNG đoán, giữ unknown + hỏi khách."""
    dec = Decision(available=True, label="order_purchase", confidence=0.3)
    router = IntentRouter(Settings(), arm=FakeArm(dec))
    r = router.route("Xin chào")  # rules -> unknown
    assert r.source == "rules"
    assert r.intent == IntentGroup.UNKNOWN
    assert r.needs_clarification is True
    assert "jev_low_confidence" in r.jev_reason


def test_router_jev_unavailable_rules_chắc_vẫn_đúng():
    """Jev thiếu key không làm sai label: rules confident -> source='rules'."""
    dec = Decision(available=False, reason="no_api_key")
    router = IntentRouter(Settings(), arm=FakeArm(dec))
    r = router.route("tôi muốn đặt hàng gói Pro")
    assert r.source == "rules"
    assert r.intent == IntentGroup.ORDER_PURCHASE
    assert r.jev_reason == "no_api_key"


def test_router_jev_unavailable_rules_mù_thì_fallback_và_hỏi_khách():
    dec = Decision(available=False, reason="no_api_key")
    router = IntentRouter(Settings(), arm=FakeArm(dec))
    r = router.route("Xin chào")
    assert r.source == "rules_fallback"
    assert r.intent == IntentGroup.UNKNOWN
    assert r.needs_clarification is True
    assert r.jev_reason == "no_api_key"


def test_route_to_goal_builds_goal():
    router = IntentRouter(Settings(jev_enabled=False), arm=FakeArm(
        Decision(available=False, reason="jev_disabled")))
    routed, goal = router.route_to_goal("giấy phép không hoạt động")
    assert goal.intent == IntentGroup.TECH_SUPPORT
    assert goal.requested_action == "support"
    assert goal.goal_id.startswith("g_")
