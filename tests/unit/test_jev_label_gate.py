"""
CỔNG CHỐNG BỊA LABEL JEV (P7c fix, 11/11) - OFFLINE, 0 token.

Lỗi gốc: Jev Choice TRÊN EMAIL VÔ NGHĨA vẫn trả label (bịa) với conf
0.06-0.43. Sản phẩm (production) đã có gate conf>=0.7 trong
intent_router.route; nhưng các nơi TIÊU DÙNG raw dec.label (record
P7c, mail_pipeline) đã bịa. Fix: JevArm.gated_label() - nhãn chỉ dùng
khi conf >= threshold, khác -> None (= hỏi khách, KHÔNG đoán).

Fix phải: (a) chặn label conf thấp, (b) giữ label conf cao, (c)
unavailable -> None.
"""
import pytest

from src.services.decisions import Decision, JevArm


def test_gate_blocks_low_confidence_label():
    d = Decision(available=True, label="tech_support", confidence=0.06)
    assert JevArm.gated_label(d) is None      # conf < 0.7 -> KHÔNG dùng


def test_gate_keeps_high_confidence_label():
    d = Decision(available=True, label="tech_support", confidence=0.98)
    assert JevArm.gated_label(d) == "tech_support"


def test_gate_unavailable_is_none():
    d = Decision(available=False, label=None, confidence=None,
                 reason="no_api_key")
    assert JevArm.gated_label(d) is None


def test_gate_boundary_0_7():
    lo = Decision(available=True, label="a", confidence=0.69)
    hi = Decision(available=True, label="a", confidence=0.70)
    assert JevArm.gated_label(lo) is None
    assert JevArm.gated_label(hi) == "a"


def test_gate_reproducible_p7c_fix():
    """3 mẫu bịa P7c (conf 0.43/0.06/0.22) -> tất cả phải bị chặn."""
    for conf in (0.43, 0.06, 0.22):
        d = Decision(available=True, label="order_purchase",
                     confidence=conf)
        assert JevArm.gated_label(d) is None, f"conf={conf} phai bi chan"
