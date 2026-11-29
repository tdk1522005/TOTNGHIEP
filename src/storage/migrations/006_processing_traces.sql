-- Secret-free request-level retrieval/decision trace for the E2E mail path.
CREATE TABLE IF NOT EXISTS processing_traces (
    trace_id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL REFERENCES cases(case_id),
    inbound_msg_id TEXT NOT NULL,
    trace_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(inbound_msg_id)
);
CREATE INDEX IF NOT EXISTS idx_processing_traces_case
    ON processing_traces(case_id, created_at);
