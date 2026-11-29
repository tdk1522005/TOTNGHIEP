-- Migration 003: tie each outbound reply to the inbound email that caused it.
-- New inbound messages with identical reply text must still receive replies.
ALTER TABLE outbox ADD COLUMN inbound_msg_id TEXT;
CREATE INDEX IF NOT EXISTS idx_outbox_inbound_msg ON outbox(inbound_msg_id);
