-- Pending Core migration; I0 assigns version and applies with the existing writer.
CREATE TABLE IF NOT EXISTS ui26_gu_actions (
 owner_ref TEXT NOT NULL,
 profile TEXT NOT NULL,
 session_id TEXT NOT NULL,
 message_id TEXT NOT NULL,
 block_id TEXT NOT NULL,
 action_key TEXT NOT NULL,
 state_revision INTEGER NOT NULL CHECK(state_revision >= 0),
 request_key TEXT NOT NULL,
 envelope_json TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('sending','accepted','unknown','rejected')),
 receipt_json TEXT NOT NULL,
 PRIMARY KEY(owner_ref,profile,session_id,message_id,block_id,action_key,state_revision),
 UNIQUE(owner_ref,profile,request_key)
);
