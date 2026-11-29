"""
Chẩn đoán arm E3 (Jev) - 1 request thật, hiện typed_error.

Chạy:  python -m scripts.diag_jev
Mục đích: biết E3 đang rớt về weighted vì cái NÀO:
  PKG_MISSING = chưa cài typesafe-sdk        -> pip install typesafe-sdk
  NO_KEY      = key không được đọc (định dạng / .env)
  API:<...>   = key/API lỗi (quota, network, base_url)
"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.config import Settings
from src.services.providers import make_jev

s = Settings()
print("key load được   :", bool(s.jev_api_key), "(prefix: (ẩn đi) ...không in key)")
print("key length      :", len(s.jev_api_key or ""))
print("base_url        :", s.jev_base_url)
print("jev_enabled     :", getattr(s, "jev_enabled", True))

# 1) package
try:
    import typesafe_sdk  # noqa: F401
    print("typesafe_sdk    : CÓ")
except Exception as e:
    print("typesafe_sdk    : KHÔNG — "
          f"{type(e).__name__}: {str(e)[:80]}  ->  pip install typesafe-sdk")

# 2) 1 request thật -> hiện typed_error (guard: chỉ 1 lần, không crash)
jev = make_jev(s)
res = jev.noul("Website của khách đầy dung lượng, khách muốn nâng gói. "
                "Đây có liên quan đến kỹ thuật không?", {})
print("---- JEV LIVE (1 request) ----")
print("ok             :", res.ok)
print("typed_error    :", res.typed_error)
print("reason (nếu any):", getattr(res, "reason", None))
print("latency_ms     :", res.latency_ms)
if not res.ok:
    te = (res.typed_error or "").upper()
    if "PKG" in te:
        print("\n==> SỬA: pip install typesafe-sdk (rồi chạy lại script này)")
    elif "KEY" in te:
        print("\n==> SỬA: key không đọc được. Kiểm tra .env: dòng "
              "TYPESAFE_API_KEY=sk-... (không nháy đôi, không khoảng trắng rỗng)")
    elif "API" in te:
        print("\n==> SỬA: API trả lỗi. Kiểm tra base_url / quota / network.")
    else:
        print("\n==> Xem typed_error ở trên để biết chính xác.")
else:
    print("\n==> JEV OK. E3 sẽ trả số THẬT. fallback_ratio phải = 0.")
