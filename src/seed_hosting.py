"""
Seed dữ liệu hosting (tuần 10).

Tách riêng khỏi `seed.py` (phần seed khách hàng) để:
- Đọc fixture lớp hosting mà không đụng phần seed chung.
- Có nguồn dữ liệu riêng cho 7 tình huống chẩn đoán.

Dữ liệu tương đối với clock cố định 2026-11-05T00:00:00Z.
Có instance đủ tình huống cho từng nhánh chẩn đoán:
  - INST-H1: active, bình thường                    -> ALREADY_ACTIVE
  - INST-H2: quota 100%                             -> QUOTA_EXCEEDED (sinh nhánh nâng gói)
  - INST-H3: SSL hết hạn                            -> SSL_EXPIRED
  - INST-H4: đang restart, còn trong cửa sổ SLA     -> IN_RESTART_WINDOW
  - INST-H5: restart xong vẫn down                  -> DOWN_AFTER_RESTART
  - INST-H6: hợp đồng hết hạn                       -> EXPIRED
  - INST-H7: restart gần nhất 0 ngày (right now)    -> RESTART_COOLDOWN_ACTIVE
"""

from datetime import timedelta

from .business.hosting_policy import HOSTING_PLANS, InstanceStatus
from .clock import parse_iso
from .storage.sqlite_store import SQLiteStore

SEED_VERSION = "anphu-hosting-fixtures-v1"

HOSTING_CUSTOMERS = [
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

# (instance_id, khách, gói, hợp đồng, domain, status, ssl_days, quota_pct,
#  restart_days_ago, restart_ready_in_minutes)
HOSTING_INSTANCES = [
    ("INST-H1", "KH-001", "HOST-BASIC", "HD-H01", "shop-minh.vn",
     InstanceStatus.ACTIVE.value, 90, 12, None, None),
    ("INST-H2", "KH-002", "HOST-BASIC", "HD-H02", "shop-chau.vn",
     InstanceStatus.ACTIVE.value, 90, 100, None, None),
    ("INST-H3", "KH-003", "HOST-PRO", "HD-H03", "shop-nam.vn",
     InstanceStatus.ACTIVE.value, -5, 40, None, None),
    ("INST-H4", "KH-004", "HOST-PRO", "HD-H04", "shop-ha.vn",
     InstanceStatus.RESTARTING.value, 90, 30, None, 5),
    ("INST-H5", "KH-005", "HOST-PRO", "HD-H05", "shop-thang.vn",
     InstanceStatus.DOWN.value, 90, 55, 1, -10),
    ("INST-H6", "KH-006", "HOST-BASIC", "HD-H06", "shop-linh.vn",
     InstanceStatus.ACTIVE.value, 90, 20, None, None),
    ("INST-H7", "KH-001", "HOST-PRO", "HD-H07", "shop-minh-vps.vn",
     InstanceStatus.ACTIVE.value, 90, 25, 0, None),
]


def seed_hosting(store: SQLiteStore, now=None,
                 seed_version: str = SEED_VERSION) -> dict:
    """Tạo dữ liệu hosting demo. Idempotent: chạy lại không nhân bản."""
    if now is None:
        now = parse_iso("2026-11-05T00:00:00Z")
    conn = store.connect()
    created = {"customers": 0, "plans": 0, "contracts": 0, "instances": 0,
               "backups": 0}

    for c in HOSTING_CUSTOMERS:
        cur = conn.execute(
            "INSERT OR IGNORE INTO customers (customer_id, name, email, phone,"
            " tax_id, created_at) VALUES (?,?,?,?,?,?)",
            (c["customer_id"], c["name"], c["email"], c["phone"], c["tax_id"],
             now.isoformat()),
        )
        created["customers"] += cur.rowcount

    for pid, p in HOSTING_PLANS.items():
        conn.execute(
            "INSERT OR IGNORE INTO hosting_plans (plan_id, name, price_vnd,"
            " duration_days, storage_mb, site_limit, supports_vps,"
            " requires_approval, active, created_at)"
            " VALUES (?,?,?,?,?,?,?,?,1,?)",
            (pid, p.name, p.price_vnd, p.duration_days, p.storage_mb,
             p.site_limit, 1 if p.supports_vps else 0,
             1 if p.requires_approval else 0, now.isoformat()),
        )
        created["plans"] += 1

    for (inst_id, cust, plan_id, contract_id, domain, status, ssl_days,
         quota_pct, restart_days_ago, ready_minutes) in HOSTING_INSTANCES:
        plan = HOSTING_PLANS[plan_id]
        # HĐ: còn hiệu lực 6 tháng (trừ INST-H6 đã hết hạn)
        if contract_id == "HD-H06":
            end = now - timedelta(days=10)
            cstatus = "expired"
        else:
            end = now + timedelta(days=180)
            cstatus = "active"
        conn.execute(
            "INSERT OR IGNORE INTO contracts (contract_id, customer_id,"
            " service_type, start_date, end_date, status, monthly_fee, auto_renew,"
            " created_at) VALUES (?,?,?,?,?,?,?,0,?)",
            (contract_id, cust, "cloud_hosting",
             (now - timedelta(days=180)).isoformat(), end.isoformat(),
             cstatus, plan.price_vnd, now.isoformat()),
        )
        created["contracts"] += 1

        last_restart = (now - timedelta(days=restart_days_ago)).isoformat() \
            if restart_days_ago is not None else None
        ready_at = None
        if ready_minutes is not None:
            ready_at = (now + timedelta(minutes=ready_minutes)).isoformat()
        conn.execute(
            "INSERT OR IGNORE INTO site_instances (instance_id, contract_id,"
            " customer_id, plan_id, domain, status, ssl_expires_at, quota_used_pct,"
            " quota_limit_mb, site_limit, uptime_90d_pct, last_restart_at,"
            " restart_ready_at, last_backup_at, restored_at, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL,?,?)",
            (inst_id, contract_id, cust, plan_id, domain, status,
             (now + timedelta(days=ssl_days)).isoformat(), quota_pct,
             plan.storage_mb, plan.site_limit, 99.2, last_restart, ready_at,
             None, now.isoformat(), now.isoformat()),
        )
        conn.execute(
            "INSERT OR IGNORE INTO site_domains (domain, instance_id, customer_id,"
            " registered_at) VALUES (?,?,?,?)",
            (domain, inst_id, cust, now.isoformat()),
        )
        created["instances"] += 1

    # 1 bản sao lưu sẵn cho INST-H1 (để demo H4 restore)
    conn.execute(
        "INSERT OR IGNORE INTO backups (backup_id, instance_id, contract_id,"
        " customer_id, label, size_mb, created_at)"
        " VALUES ('bkp-seed-h1','INST-H1','HD-H01','KH-001','backup-seed-h1',?,?)",
        (int(HOSTING_PLANS["HOST-BASIC"].storage_mb * 0.12), now.isoformat()),
    )
    created["backups"] += 1

    return created