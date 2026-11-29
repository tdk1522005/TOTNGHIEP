-- Migration 002: domain hosting (tuần 10).
--
-- MUC DO: bo sung bang moi. KHONG doi bang cu (products/licenses/devices giu
-- nguyen de 49 test hien tai van xanh, va de so sanh arm E0).
-- Cac bang moi mo phong hosting: moi "site instance" la 1 website duoc cap.
--
-- Vì sao thêm bảng mới thay vì đổi tên bảng cũ:
--   1) Giữ lớp PDFDesk cũ để ablation E0 (đề cương yêu cầu so sánh arm).
--   2) 49 test hiện có tham chiếu PDF-BASIC/PDF-PRO - không phá.
--   3) Đổi tên + đổi schema là việc làm ở bước sau (đổi fixture + engine).
--
-- LƯU Ý: bảng `contracts` CHƯA tồn tại trong migration 001 (hợp đồng gốc nằm
-- ở data/mock/contracts.json, chưa nạp vào DB). Vì vậy migration này tạo
-- `contracts` + `invoices` trước rồi mới tạo bảng con có FK trỏ tới.

CREATE TABLE IF NOT EXISTS contracts (
    contract_id   TEXT PRIMARY KEY,
    customer_id   TEXT NOT NULL,
    service_type  TEXT NOT NULL DEFAULT 'cloud_hosting',
    start_date    TEXT NOT NULL,
    end_date      TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'active',   -- active|expired|cancelled
    monthly_fee   INTEGER NOT NULL DEFAULT 0,
    auto_renew    INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL,
    FOREIGN KEY (customer_id) REFERENCES customers(customer_id)
);

CREATE TABLE IF NOT EXISTS invoices (
    invoice_id    TEXT PRIMARY KEY,
    customer_id   TEXT NOT NULL,
    contract_id   TEXT NOT NULL,
    amount        INTEGER NOT NULL,
    issue_date    TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'paid',      -- paid|unpaid|void
    FOREIGN KEY (contract_id) REFERENCES contracts(contract_id)
);

-- hosting_plans: 4 goi dich vu (Basic/Pro/Business/VPS).
CREATE TABLE IF NOT EXISTS hosting_plans (
    plan_id        TEXT PRIMARY KEY,
    name           TEXT NOT NULL,
    price_vnd      INTEGER NOT NULL,
    duration_days  INTEGER NOT NULL,
    storage_mb     INTEGER NOT NULL,
    site_limit     INTEGER NOT NULL,
    supports_vps   INTEGER NOT NULL DEFAULT 0,
    requires_approval INTEGER NOT NULL DEFAULT 0,
    active         INTEGER NOT NULL DEFAULT 1,
    created_at     TEXT NOT NULL
);

-- site_instances: trạng thái thật của 1 website (đọc được để kiểm chứng).
CREATE TABLE IF NOT EXISTS site_instances (
    instance_id     TEXT PRIMARY KEY,
    contract_id     TEXT NOT NULL,
    customer_id     TEXT NOT NULL,
    plan_id         TEXT NOT NULL,
    domain          TEXT,
    status          TEXT NOT NULL DEFAULT 'active',  -- active|restarting|down|none
    ssl_expires_at  TEXT,
    quota_used_pct  INTEGER NOT NULL DEFAULT 0,      -- 0..100
    quota_limit_mb  INTEGER NOT NULL DEFAULT 0,
    site_limit      INTEGER NOT NULL DEFAULT 1,
    uptime_90d_pct  REAL NOT NULL DEFAULT 100.0,
    last_restart_at TEXT,
    restart_ready_at TEXT,                           -- restart có hiệu lực từ lúc nào
    last_backup_at  TEXT,
    restored_at     TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    FOREIGN KEY (contract_id) REFERENCES contracts(contract_id)
);

-- backups: mỗi bản sao lưu là 1 bản ghi có thể khôi phục.
CREATE TABLE IF NOT EXISTS backups (
    backup_id     TEXT PRIMARY KEY,
    instance_id   TEXT NOT NULL,
    contract_id   TEXT NOT NULL,
    customer_id   TEXT NOT NULL,
    label         TEXT NOT NULL,
    size_mb       INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL,
    FOREIGN KEY (instance_id) REFERENCES site_instances(instance_id)
);

-- site_domains: domain đã đăng ký (khách có thể có nhiều domain).
CREATE TABLE IF NOT EXISTS site_domains (
    domain        TEXT PRIMARY KEY,
    instance_id   TEXT NOT NULL,
    customer_id   TEXT NOT NULL,
    registered_at TEXT NOT NULL,
    FOREIGN KEY (instance_id) REFERENCES site_instances(instance_id)
);

CREATE INDEX IF NOT EXISTS idx_contracts_customer ON contracts(customer_id);
CREATE INDEX IF NOT EXISTS idx_site_instances_contract ON site_instances(contract_id);
CREATE INDEX IF NOT EXISTS idx_site_instances_customer ON site_instances(customer_id);
CREATE INDEX IF NOT EXISTS idx_backups_instance ON backups(instance_id);