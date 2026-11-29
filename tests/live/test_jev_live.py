"""
Live test Jev (TypeSafe System One) — CẦN API key thật.

Mặc định SKIPPED nếu thiếu key hoặc thiếu package. KHÔNG bao giờ mock kết quả
Jev: nếu test chạy được thì đó là số thật từ API.

Cách chạy:
    export TYPESAFE_API_KEY=...        # hoặc DATN_JEV_API_KEY
    pytest tests/live/test_jev_live.py -v -s

Ghi kết quả vào data card (mục "Jev"): model version, latency, usage tokens,
giá nếu có. Chạy 1 lần trước khi dùng Jev làm arm thực nghiệm.
"""

import os

import pytest

from src.services.providers import make_jev
from src.config import Settings


def _has_key() -> bool:
    return bool((os.environ.get("TYPESAFE_API_KEY") or "").strip() or
                (os.environ.get("DATN_JEV_API_KEY") or "").strip())


def _has_sdk() -> bool:
    try:
        import typesafe_sdk  # noqa: F401
        return True
    except Exception:
        return False


pytestmark = pytest.mark.live

requires_key = pytest.mark.skipif(
    not _has_key(), reason="chưa có TYPESAFE_API_KEY - live test bị skip")
requires_sdk = pytest.mark.skipif(
    not _has_sdk(), reason="chưa cài typesafe-sdk (pip install typesafe-sdk)")


@requires_key
@requires_sdk
def test_jev_ping_real():
    """1 request thật: noul 'is this about billing?'. Ghi model/version/usage."""
    settings = Settings()
    jev = make_jev(settings)
    assert jev.configured, "phải có key"
    res = jev.ping()
    print("\n--- JEV LIVE ---")
    print("model      :", res.model)
    print("noul       :", res.value)
    print("confidence :", res.confidence)
    print("usage      :", res.usage)
    print("latency_ms :", res.latency_ms)
    print("request_id :", res.request_id)
    print("typed_error:", res.typed_error)
    assert res.ok, f"Jev lỗi: {res.typed_error}"
    assert res.value is not None and 0.0 <= float(res.value) <= 1.0


@requires_key
@requires_sdk
def test_jev_choice_real():
    """Choice thật: phân loại 1 email vào nhóm yêu cầu (dùng cho intent arm)."""
    settings = Settings()
    jev = make_jev(settings)
    email = ("Tôi đã thanh toán gói Pro nhưng giấy phép vẫn chưa được cấp, "
             "đơn hàng của tôi cần hỗ trợ gấp.")
    res = jev.choice(
        "Yêu cầu này thuộc nhóm nào?",
        {"email": email},
        ["order_purchase", "tech_support", "out_of_scope"],
    )
    print("\n--- JEV CHOICE ---")
    print("model       :", res.model)
    print("choice      :", res.value)
    print("confidence  :", res.confidence)
    print("probabilities:", res.probabilities)
    print("usage       :", res.usage)
    assert res.ok, f"Jev lỗi: {res.typed_error}"
    assert res.value in ("order_purchase", "tech_support", "out_of_scope")
    assert abs(sum(res.probabilities.values()) - 1.0) < 0.01


@requires_key
@requires_sdk
def test_jev_score_real():
    """Score thật: đánh giá mức độ cần người duyệt (approval arm)."""
    settings = Settings()
    jev = make_jev(settings)
    state = {"email": "Tôi cần chuyển giấy phép sang máy mới ngay hôm nay, "
                      "tôi vừa chuyển máy tuần trước."}
    res = jev.score(
        "Mức độ cần người cấp quản phê duyệt?",
        state, ["none", "low", "high"],
    )
    print("\n--- JEV SCORE ---")
    print("model      :", res.model)
    print("score      :", res.value)
    print("confidence :", res.confidence)
    print("legend     :", res.legend)
    print("usage      :", res.usage)
    assert res.ok, f"Jev lỗi: {res.typed_error}"


def test_jev_without_key_returns_typed_error_not_fake():
    """Không key -> typed_error rõ ràng, KHÔNG trả kết quả giả (A-rule)."""
    jev = make_jev(Settings(jev_api_key=None))
    if jev.configured:  # máy dev có key trong env -> bỏ qua
        pytest.skip("môi trường có key")
    res = jev.ping()
    assert not res.ok
    assert res.typed_error == "NO_KEY"
    assert res.value is None
