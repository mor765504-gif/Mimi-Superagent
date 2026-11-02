-- AssistHub Lean Core schema v6 delta (controller-owned). Applied after v5.
-- Staged actions carry their payload and their result, so an approval can be bound to
-- the exact content it approved and an execution leaves a receipt.
ALTER TABLE action_requests ADD COLUMN payload_json TEXT NOT NULL DEFAULT '{}';
ALTER TABLE action_requests ADD COLUMN subject_id TEXT;       -- event_id / waiting_id it concerns
ALTER TABLE action_requests ADD COLUMN summary TEXT;          -- one line for the card
ALTER TABLE action_requests ADD COLUMN receipt_json TEXT;     -- what actually happened
ALTER TABLE action_requests ADD COLUMN executed_at TEXT;
