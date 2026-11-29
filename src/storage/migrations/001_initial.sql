-- Migration 001: schema v2 (tài liệu bàn giao §7)
-- Plan/arguments/result lưu dạng JSON đã validate trong cột TEXT.

CREATE TABLE IF NOT EXISTS schema_migrations (
    version     INTEGER PRIMARY KEY,
    applied_at  TEXT NOT NULL,
    description TEXT
);

-- ------------------------------------------------------------ hội thoại
CREATE TABLE IF NOT EXISTS messages (
    message_id          TEXT PRIMARY KEY,
    provider            TEXT NOT NULL,
    external_message_id TEXT NOT NULL,
    external_thread_id  TEXT,
    in_reply_to         TEXT,
    sender              TEXT NOT NULL,
    recipients          TEXT NOT NULL DEFAULT '[]',
    subject             TEXT NOT NULL DEFAULT '',
    raw_body            TEXT NOT NULL,
    normalized_body     TEXT NOT NULL,
    received_at         TEXT NOT NULL,
    content_hash        TEXT NOT NULL,
    created_at          TEXT NOT NULL,
    -- chống trùng email: cùng provider + mailbox + external id chỉ nhận 1 lần
    UNIQUE (provider, sender, external_message_id)
);

CREATE TABLE IF NOT EXISTS cases (
    case_id          TEXT PRIMARY KEY,
    processing_state TEXT NOT NULL,
    sender           TEXT,
    customer_id      TEXT,
    plan_revision   INTEGER NOT NULL DEFAULT 0,
    delivery_state  TEXT NOT NULL DEFAULT 'pending',
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    metadata        TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS case_messages (
    case_id    TEXT NOT NULL,
    message_id TEXT NOT NULL,
    PRIMARY KEY (case_id, message_id),
    FOREIGN KEY (case_id) REFERENCES cases(case_id),
    FOREIGN KEY (message_id) REFERENCES messages(message_id)
);

-- ------------------------------------------------------------ điều phối
CREATE TABLE IF NOT EXISTS goals (
    goal_id       TEXT PRIMARY KEY,
    case_id       TEXT NOT NULL,
    intent        TEXT NOT NULL,
    requested_action TEXT NOT NULL,
    entities      TEXT NOT NULL DEFAULT '{}',
    source_spans  TEXT NOT NULL DEFAULT '[]',
    conditions    TEXT NOT NULL DEFAULT '[]',
    constraints   TEXT NOT NULL DEFAULT '[]',
    uncertainties TEXT NOT NULL DEFAULT '[]',
    state         TEXT NOT NULL DEFAULT 'pending',
    created_at    TEXT NOT NULL,
    FOREIGN KEY (case_id) REFERENCES cases(case_id)
);

CREATE TABLE IF NOT EXISTS tasks (
    task_id       TEXT PRIMARY KEY,
    case_id       TEXT NOT NULL,
    goal_id       TEXT NOT NULL,
    revision      INTEGER NOT NULL DEFAULT 1,
    handler       TEXT NOT NULL,
    arguments     TEXT NOT NULL DEFAULT '{}',
    depends_on    TEXT NOT NULL DEFAULT '[]',
    condition     TEXT,
    state         TEXT NOT NULL DEFAULT 'pending',
    wait_reason   TEXT,
    wait_detail   TEXT,
    attempts      INTEGER NOT NULL DEFAULT 0,
    next_attempt_at TEXT,
    result_ref    TEXT,
    version       INTEGER NOT NULL DEFAULT 1,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    FOREIGN KEY (case_id) REFERENCES cases(case_id),
    FOREIGN KEY (goal_id) REFERENCES goals(goal_id)
);
CREATE INDEX IF NOT EXISTS idx_tasks_case ON tasks(case_id);
CREATE INDEX IF NOT EXISTS idx_tasks_state ON tasks(state);
CREATE INDEX IF NOT EXISTS idx_tasks_due ON tasks(state, next_attempt_at);

CREATE TABLE IF NOT EXISTS plans (
    case_id      TEXT NOT NULL,
    revision     INTEGER NOT NULL,
    goals        TEXT NOT NULL DEFAULT '[]',
    tasks        TEXT NOT NULL DEFAULT '[]',
    template_version TEXT NOT NULL,
    policy_version   TEXT NOT NULL,
    kb_snapshot  TEXT,
    created_at   TEXT NOT NULL,
    PRIMARY KEY (case_id, revision)
);

CREATE TABLE IF NOT EXISTS events (
    event_id          TEXT PRIMARY KEY,
    source            TEXT NOT NULL,
    external_event_id TEXT NOT NULL,
    type              TEXT NOT NULL,
    case_id           TEXT,
    object_correlation TEXT NOT NULL DEFAULT '{}',
    actor             TEXT,
    occurred_at       TEXT NOT NULL,
    payload           TEXT NOT NULL DEFAULT '{}',
    processed_at      TEXT,
    created_at        TEXT NOT NULL,
    -- event lặp chỉ áp dụng 1 lần
    UNIQUE (source, external_event_id)
);
CREATE INDEX IF NOT EXISTS idx_events_case ON events(case_id);

CREATE TABLE IF NOT EXISTS action_receipts (
    receipt_id      TEXT PRIMARY KEY,
    action_id       TEXT NOT NULL,
    action_type     TEXT NOT NULL,
    action_key      TEXT NOT NULL,
    case_id         TEXT,
    goal_id         TEXT,
    task_id         TEXT,
    status          TEXT NOT NULL,
    business_object_ids TEXT NOT NULL DEFAULT '[]',
    outputs         TEXT NOT NULL DEFAULT '{}',
    error_code      TEXT,
    retryable       INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL,
    -- cùng action_key không tạo receipt thứ hai (chống thực thi trùng)
    UNIQUE (action_key)
);

CREATE TABLE IF NOT EXISTS approvals (
    approval_id     TEXT PRIMARY KEY,
    case_id         TEXT NOT NULL,
    task_id         TEXT NOT NULL,
    plan_revision   INTEGER NOT NULL,
    arguments_hash  TEXT NOT NULL,
    policy_version  TEXT NOT NULL,
    decision        TEXT,
    actor           TEXT,
    created_at      TEXT NOT NULL,
    expires_at      TEXT,
    decided_at      TEXT
);
CREATE INDEX IF NOT EXISTS idx_approvals_task ON approvals(task_id);

-- ------------------------------------------------------------ nghiệp vụ
CREATE TABLE IF NOT EXISTS customers (
    customer_id TEXT PRIMARY KEY,
    name        TEXT NOT NULL,
    email       TEXT NOT NULL,
    phone       TEXT,
    tax_id      TEXT,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS products (
    product_id       TEXT PRIMARY KEY,
    name             TEXT NOT NULL,
    kind             TEXT NOT NULL,
    price_vnd        INTEGER NOT NULL,
    duration_days    INTEGER NOT NULL,
    max_devices      INTEGER NOT NULL,
    active           INTEGER NOT NULL DEFAULT 1,
    created_at       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS orders (
    order_id       TEXT PRIMARY KEY,
    customer_id    TEXT NOT NULL,
    product_id     TEXT NOT NULL,
    order_type     TEXT NOT NULL,          -- new | upgrade
    amount_vnd     INTEGER NOT NULL,
    currency       TEXT NOT NULL DEFAULT 'VND',
    status         TEXT NOT NULL,           -- awaiting_payment | paid | expired | cancelled
    from_product_id TEXT,
    quoted_at      TEXT NOT NULL,
    expires_at     TEXT NOT NULL,
    paid_at        TEXT,
    transaction_id TEXT,
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_orders_customer ON orders(customer_id);

CREATE TABLE IF NOT EXISTS payments (
    payment_id     TEXT PRIMARY KEY,
    order_id       TEXT NOT NULL,
    amount_vnd     INTEGER NOT NULL,
    currency       TEXT NOT NULL,
    transaction_id TEXT NOT NULL,
    source         TEXT NOT NULL,
    received_at    TEXT NOT NULL,
    FOREIGN KEY (order_id) REFERENCES orders(order_id)
);

CREATE TABLE IF NOT EXISTS licenses (
    license_id   TEXT PRIMARY KEY,
    customer_id  TEXT NOT NULL,
    product_id   TEXT NOT NULL,
    order_id     TEXT NOT NULL UNIQUE,     -- 1 order -> 1 license, không cấp 2 lần
    status       TEXT NOT NULL,            -- active | expired | revoked
    issued_at    TEXT NOT NULL,
    expires_at   TEXT NOT NULL,
    max_devices INTEGER NOT NULL,
    -- lần chuyển thiết bị TỰ PHỤC VỤ gần nhất (chính sách 1 lần / 30 ngày)
    last_transfer_at TEXT,
    version      INTEGER NOT NULL DEFAULT 1,
    updated_at   TEXT NOT NULL,
    FOREIGN KEY (order_id) REFERENCES orders(order_id)
);
CREATE INDEX IF NOT EXISTS idx_licenses_customer ON licenses(customer_id);

CREATE TABLE IF NOT EXISTS devices (
    device_id     TEXT PRIMARY KEY,
    customer_id   TEXT NOT NULL,
    license_id    TEXT,
    label         TEXT,
    registered_at TEXT NOT NULL,
    released_at   TEXT,
    status        TEXT NOT NULL DEFAULT 'active'
);
CREATE INDEX IF NOT EXISTS idx_devices_license ON devices(license_id);
CREATE INDEX IF NOT EXISTS idx_devices_customer ON devices(customer_id);

-- ------------------------------------------------------------ giao tiếp
CREATE TABLE IF NOT EXISTS outbox (
    outbox_id        TEXT PRIMARY KEY,
    case_id          TEXT NOT NULL,
    recipient        TEXT NOT NULL,
    subject          TEXT NOT NULL,
    body             TEXT NOT NULL,
    status           TEXT NOT NULL,          -- pending | sent | failed | unknown
    notification_kind TEXT NOT NULL DEFAULT 'reply',
    outcome_hash     TEXT NOT NULL,
    attempts         INTEGER NOT NULL DEFAULT 0,
    last_error       TEXT,
    created_at       TEXT NOT NULL,
    sent_at          TEXT,
    -- cùng (case, revision, kind, hash) chỉ gửi 1 lần
    UNIQUE (case_id, notification_kind, outcome_hash)
);
CREATE INDEX IF NOT EXISTS idx_outbox_status ON outbox(status);

CREATE TABLE IF NOT EXISTS identity_challenges (
    challenge_id TEXT PRIMARY KEY,
    case_id      TEXT,
    customer_id  TEXT,
    action       TEXT NOT NULL,
    code_hash    TEXT NOT NULL,
    expires_at   TEXT NOT NULL,
    attempts     INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    status       TEXT NOT NULL DEFAULT 'pending',
    created_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS mailbox_cursors (
    provider   TEXT NOT NULL,
    mailbox_id TEXT NOT NULL,
    cursor     TEXT,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (provider, mailbox_id)
);
