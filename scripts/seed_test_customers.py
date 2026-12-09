"""Seed 4 KHÁCH TEST (19/11) - ma trận "đã dùng / chưa dùng" dịch vụ.

Mục đích (yêu cầu user 19/11): mock data để test đủ 4 email:
  - 2311554980@nttu.edu.vn : ĐÃ DÙNG, web DOWN   -> luồng check->khởi động
  - dk542641502@gmail.com  : ĐÃ DÙNG + CÓ CRED   -> đổi mật khẩu thành công
  - tdkhanh1502@gmail.com  : ĐÃ DÙNG (shop-khanh.vn, active)
  - aklnguyen103@gmail.com : CHƯA ĐĂNG KÝ (chỉ customer, KHÔNG có hosting
    set) -> luồng khách mới (mua gói / hỗ trợ chưa dùng dịch vụ)

Tương thích với --register: dùng CÙNG công thức
KH-TEST-{sha256(email)%9000+1000} (agent._apply_register) -> id khách
DỐNG khi chạy agent --register cùng email (idempotent, không trùng).

Dùng:
  python -m scripts.seed_test_customers
  python -m scripts.seed_test_customers --db data/runtime/demo.db
Cần: .env đã có 4 email ở DATN_EMAIL_TEST_RECIPIENTS (allowlist test),
khi chạy local hosting: python -m src.business.local_hosting_sim
  --sync-db <db> (đồng bộ service thật theo site_instances).
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.clock import get_clock
from src.config import get_settings
from src.storage.sqlite_store import SQLiteStore
from src.runtime.agent import _apply_register

# (email, domain, status) - aklnguyen: CHỈ customer, KHÔNG hosting set
SEED_SPECS = [
    "2311554980@nttu.edu.vn:web-truong.edu.vn:down",
    "dk542641502@gmail.com:dk-shop.vn:active",
    "tdkhanh1502@gmail.com:shop-khanh.vn:active",
    "aklnguyen103@gmail.com",  # không domain -> chưa dùng dịch vụ
]
# Những khách "đã dùng dịch vụ" -> cấp credential (account quản trị)
WITH_CREDENTIALS = ["dk542641502@gmail.com", "tdkhanh1502@gmail.com"]


def _cid_of(email: str) -> str:
    import hashlib
    h = int(hashlib.sha256(email.encode()).hexdigest(), 16)
    return f"KH-TEST-{h % 9000 + 1000}"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Seed 4 khách test (ma trận đã/chưa dùng)")
    ap.add_argument("--db", default="data/runtime/demo.db")
    args = ap.parse_args(argv)
    s = get_settings()
    s.db_path = Path(args.db)
    s.ensure_runtime_dir()
    store = SQLiteStore(Path(args.db), get_clock(s))
    store.migrate()
    clock = get_clock(s)

    _apply_register(store, clock, SEED_SPECS)

    # credential cho khách "đã dùng" (idempotent: đã có -> giữ nguyên)
    from src.business.credentials import CredentialService
    cs = CredentialService(store, clock)
    for email in WITH_CREDENTIALS:
        r = cs.issue_for_customer(_cid_of(email), email, actor="seed")
        print(f"[seed] credential {email} -> "
              f"{'CAP MỚI' if r.get('password') else 'đã có (idempotent)'}")
    print("[seed] xong. Chạy lại: python -m src.business.local_hosting_sim "
          f"--sync-db {args.db}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
