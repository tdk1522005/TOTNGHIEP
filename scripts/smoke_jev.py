"""
Smoke test Jev (TypeSafe System One) từ CLI.

    python -m scripts.smoke_jev                 # 3 câu hỏi mẫu
    python -m scripts.smoke_jev --model jev-latest

Không có TYPESAFE_API_KEY -> in hướng dẫn và exit code 2 (KHÔNG bịa kết quả).
Có key -> gọi API thật, in model/version/usage/latency để đưa vào data card.
"""

import argparse
import sys

from src.config import Settings
from src.services.decisions import JevArm


def main(argv=None):
    ap = argparse.ArgumentParser(description="Smoke test Jev (TypeSafe)")
    ap.add_argument("--model", default=None, help="ghi đè model (mặc định jev-latest)")
    ap.add_argument("--email", default=None, help="email để thử phân loại intent")
    args = ap.parse_args(argv)

    settings = Settings(jev_model=args.model) if args.model else Settings()
    if not settings.jev_api_key:
        print("CHƯA CÓ KEY.\n"
              "Đặt key rồi chạy lại (PowerShell):\n"
              "  $env:TYPESAFE_API_KEY = \"<key lấy ở console.typesafe.ai/keys>\"\n"
              "  python -m scripts.smoke_jev\n"
              "Key KHÔNG được ghi vào file/DB/source (chỉ qua env).")
        return 2

    arm = JevArm(settings)
    email = args.email or (
        "Tôi đã thanh toán gói Pro nhưng giấy phép vẫn chưa được cấp, "
        "đơn hàng của tôi cần hỗ trợ gấp.")

    print(f"model    : {settings.jev_model}")
    print(f"base_url : {settings.jev_base_url}")
    print("-" * 70)

    print("\n[1] Noul — grounding: claim có được evidence hỗ trợ?")
    d = arm.ground_claim("Khách đã thanh toán gói Pro",
                          "Khách ghi: tôi đã thanh toán gói Pro nhưng chưa có giấy phép.")
    print(f"    available={d.available} value={d.value} confidence={d.confidence} "
          f"reason={d.reason}")

    print("\n[2] Choice — phân loại ý định:")
    d = arm.classify_intent(email)
    print(f"    available={d.available} label={d.label} confidence={d.confidence}")
    print(f"    probabilities={d.probabilities}")
    print(f"    model={d.model} usage={d.usage} latency_ms={d.latency_ms}")

    print("\n[3] Score — đánh giá mức cần người duyệt:")
    from src.services.providers import make_jev
    res = make_jev(settings).score(
        "Mức độ cần người cấp quản phê duyệt xử lý?",
        {"email": email}, ["none", "low", "high"])
    print(f"    available={res.ok} score={res.value} confidence={res.confidence} "
          f"legend={res.legend}")
    print(f"    model={res.model} usage={res.usage} latency_ms={res.latency_ms}")

    print("\n" + "-" * 70)
    print("GHI vào data card (mục Jev): model, latency, usage tokens, giá/điểm 1 request.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
