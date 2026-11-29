"""
Test Jev decision arm (OFFLINE - không cần key/package thật, A28).

Kiểm chứng hành vi "an toàn" của arm, KHÔNG bịa kết quả Jev:
- arm disabled   -> Decision(available=False, reason='jev_disabled')
- arm enabled mà thiếu key -> Decision(available=False, reason='no_api_key')
- is_confident chỉ True khi available + confidence >= threshold
- as_record đủ field cho data card

KẾT QUẢ JEV THẬT (label/score thật) chỉ xuất hiện trong tests/live khi có key.
"""

import pytest

from src.config import Settings
from src.services.decisions import Decision, JevArm, INTENT_CRITERIA


def _settings_with_key() -> Settings:
    return Settings(jev_api_key="test-key-not-real")


def test_disabled_arm_does_not_call():
    arm = JevArm(Settings(jev_enabled=False, jev_api_key="x"),
                 enabled=False)
    d = arm.classify_intent("email gì đó")
    assert d.available is False
    assert d.reason == "jev_disabled"
    assert d.label is None  # KHÔNG bịa intent khi arm tắt


def test_enabled_but_no_key_returns_typed_reason():
    """Arm bật nhưng thiếu key -> available=False, reason rõ, không mock."""
    arm = JevArm(Settings(jev_enabled=True, jev_api_key=None), enabled=True)
    d = arm.classify_intent("email gì đó")
    assert d.available is False
    assert d.reason in ("no_api_key", "PKG_MISSING")
    # quan trọng: label KHÔNG được giả mạo
    assert d.label is None

    d2 = arm.ground_claim("claim", "evidence")
    assert d2.available is False and d2.value is None
    d3 = arm.rerank("q", ["p1", "p2"])
    assert d3.available is False and d3.scores == {}


def test_is_confident_requires_available_and_threshold():
    # arm chạy được, confidence cao -> tự động OK
    assert JevArm.is_confident(Decision(available=True, confidence=0.9))
    # confidence thấp -> phải hỏi khách, không tự động
    assert not JevArm.is_confident(Decision(available=True, confidence=0.3))
    # không chạy được -> không tự động dù có số
    assert not JevArm.is_confident(Decision(available=False, confidence=1.0))


def test_record_shape_for_data_card():
    d = Decision(available=False, reason="no_api_key", model="jev-latest")
    rec = d.as_record()
    for k in ("available", "label", "value", "confidence", "model",
              "usage", "latency_ms", "reason", "typed_error"):
        assert k in rec


def test_intent_criteria_covers_scope_v2():
    # 3 nhóm scope v2 phải hiện diện để Jev phân loại đủ (out_of_scope quan trọng)
    assert set(INTENT_CRITERIA) == {"order_purchase", "tech_support", "out_of_scope"}


def test_empty_passages_rerank_is_noop_not_error():
    arm = JevArm(Settings(jev_enabled=False), enabled=False)
    d = arm.rerank("q", [])
    assert d.available is False and d.reason == "jev_disabled"
