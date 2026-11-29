-- Migration 004: bảng escalations (Orchestration V2).
-- Khi postcondition verify THẤT BẠI (vd restart xong vẫn down) hoặc goal
-- ngoài phạm vi (OOT) -> ghi escalation record có TRACE (case, goal,
-- receipts, lý do, trạng thái mở/chốt) - không chỉ là 1 câu text "chuyển
-- bộ phận". Nhân viên/nhánh sau đọc được ĐỦ căn cứ để xử lý tiếp.
CREATE TABLE IF NOT EXISTS escalations (
    escalation_id  TEXT PRIMARY KEY,
    case_id        TEXT NOT NULL,
    goal_id        TEXT,
    reason_code    TEXT NOT NULL,           -- mã có kiểu (RESTART_FAILED, UPGRADE_RECOMMENDED, OUT_OF_SCOPE...)
    detail         TEXT NOT NULL DEFAULT '',
    trace_refs     TEXT NOT NULL DEFAULT '[]',  -- receipt_id đã chạy (bằng chứng)
    next_step      TEXT NOT NULL DEFAULT '',
    state          TEXT NOT NULL DEFAULT 'open', -- open | resolved
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL DEFAULT '',
    resolved_at    TEXT,
    FOREIGN KEY (case_id) REFERENCES cases(case_id)
);
CREATE INDEX IF NOT EXISTS idx_escalations_case ON escalations(case_id);
