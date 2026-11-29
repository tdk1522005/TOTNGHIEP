-- (17/11) Luong "khach moi mua + cap quyen": tai khoan quan tri cho khach.
-- Mat khau luu HASH (sha256(salt|pw)) - KHONG luu plaintext.
-- Plaintext chi xuat hien 1 lan: trong receipt site.issue -> email ket qua.
CREATE TABLE IF NOT EXISTS customer_credentials (
    credential_id   TEXT PRIMARY KEY,
    customer_id     TEXT NOT NULL UNIQUE,
    email           TEXT NOT NULL,
    password_hash   TEXT NOT NULL,      -- sha256(salt | password)
    salt            TEXT NOT NULL,
    issued_at       TEXT NOT NULL,
    issued_by       TEXT NOT NULL,      -- 'system' (cap lan dau sau thanh toan)
    change_count    INTEGER NOT NULL DEFAULT 0,
    last_changed_at TEXT,
    status          TEXT NOT NULL DEFAULT 'active',
    FOREIGN KEY (customer_id) REFERENCES customers(customer_id)
);

-- Audit moi lan doi mat khau (ai, luu, thay boi ai)
CREATE TABLE IF NOT EXISTS credential_changes (
    change_id       TEXT PRIMARY KEY,
    credential_id   TEXT NOT NULL,
    actor           TEXT NOT NULL,      -- 'system' | 'nv-web' | 'customer'
    changed_at      TEXT NOT NULL,
    FOREIGN KEY (credential_id) REFERENCES customer_credentials(credential_id)
);
