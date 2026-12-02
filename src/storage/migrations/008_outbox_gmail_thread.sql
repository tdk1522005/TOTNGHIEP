ALTER TABLE outbox ADD COLUMN gmail_thread_id TEXT;
CREATE INDEX IF NOT EXISTS idx_outbox_gmail_thread ON outbox(gmail_thread_id);
