"""
Seed dữ liệu khách hàng (tuần 10, phương án B).

PHƯƠNG ÁN B (06/11): lớp PDFDesk đã vô hiệu hoàn toàn. File này KHÔNG seed
gói PDFDesk / giấy phép / thiết bị nữa - chỉ seed bảng `customers` (dùng
chung cho lớp hosting) và gọi `seed_hosting()` để tạo gói + website fixture.

Lưu ý: `hosting_plans` / `contracts` / `site_instances` / `backups` được seed
trong `seed_hosting.py` (lớp hosting). Bảng `licenses` / `devices` / `products`
trong migration 001 vẫn còn trong DB nhưng KHÔNG còn code nào đọc/ghi - đó là
quyết định "giữ bảng DB, vô hiệu code" để không mất đường lui.
"""

from .business.hosting_policy import HOSTING_PLANS
from .seed_hosting import seed_hosting

SEED_VERSION = "anphu-customers-v2"

CUSTOMERS = [
    {"customer_id": "KH-001", "name": "Nguyễn Minh Anh", "email": "minhanh@example.vn",
     "phone": "0901234567", "tax_id": "0123456789"},
    {"customer_id": "KH-002", "name": "Trần Bảo Châu", "email": "baochau@example.vn",
     "phone": "0912345678", "tax_id": "9876543210"},
    {"customer_id": "KH-003", "name": "Lê Hoàng Nam", "email": "hoangnam@example.vn",
     "phone": "0934567890", "tax_id": "5678901234"},
    {"customer_id": "KH-004", "name": "Phạm Thu Hà", "email": "thuha@example.vn",
     "phone": "0987654321", "tax_id": "1122334455"},
    {"customer_id": "KH-005", "name": "Vũ Đức Thắng", "email": "ducthang@example.vn",
     "phone": "0976543210", "tax_id": "5566778899"},
    {"customer_id": "KH-006", "name": "Đặng Khánh Linh", "email": "khanhlinh@example.vn",
     "phone": "0965432109", "tax_id": "4433221100"},
]


def seed(store, now=None, seed_version: str = SEED_VERSION) -> dict:
    """Tạo dữ liệu demo. Idempotent: chạy lại không nhân bản."""
    from datetime import timedelta, timezone
    if now is None:
        from .clock import parse_iso
        now = parse_iso("2026-11-05T00:00:00Z")
    conn = store.connect()
    created = {"customers": 0, "plans": 0, "contracts": 0, "instances": 0,
               "backups": 0}

    for c in CUSTOMERS:
        cur = conn.execute(
            "INSERT OR IGNORE INTO customers (customer_id, name, email, phone,"
            " tax_id, created_at) VALUES (?,?,?,?,?,?)",
            (c["customer_id"], c["name"], c["email"], c["phone"], c["tax_id"],
             now.isoformat()),
        )
        created["customers"] += cur.rowcount

    # Lớp hosting: gói dịch vụ + hợp đồng + website fixture + backup mẫu.
    sub = seed_hosting(store, now=now)
    for k, v in sub.items():
        created[k] = created.get(k, 0) + v

    return created
