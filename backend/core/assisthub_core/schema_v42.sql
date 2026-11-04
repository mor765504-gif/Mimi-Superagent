-- Core-owned UI routes. No native session/business tables are modified.
CREATE TABLE ui26_profile_routes (
 route_id TEXT PRIMARY KEY,
 principal TEXT NOT NULL,
 core_profile TEXT NOT NULL,
 bot_id TEXT NOT NULL,
 hermes_profile TEXT NOT NULL,
 native_sid TEXT NOT NULL UNIQUE, -- immutable reserved creation SID
 effective_native_sid TEXT NOT NULL,
 authorization_generation INTEGER NOT NULL CHECK(authorization_generation > 0),
 state TEXT NOT NULL CHECK(state IN ('pending_native','unknown_native_outcome','active','conflict','revoked')),
 revision INTEGER NOT NULL CHECK(revision > 0),
 config_revision TEXT NOT NULL,
 title TEXT NOT NULL,
 bootstrap_slot TEXT,
 attempt_id TEXT,
 created_at REAL NOT NULL,
 updated_at REAL NOT NULL,
 UNIQUE(principal,core_profile,bot_id,bootstrap_slot)
);
CREATE TABLE ui26_profile_creates (
 principal TEXT NOT NULL,
 core_profile TEXT NOT NULL,
 operation TEXT NOT NULL CHECK(operation IN ('create','bootstrap')),
 request_key TEXT NOT NULL,
 fingerprint TEXT NOT NULL,
 operation_id TEXT NOT NULL UNIQUE,
 route_id TEXT NOT NULL REFERENCES ui26_profile_routes(route_id),
 PRIMARY KEY(principal,core_profile,operation,request_key)
);
-- Includes reserved aliases; only an active route makes an alias usable.
CREATE TABLE ui26_profile_aliases (
 native_sid TEXT PRIMARY KEY,
 route_id TEXT NOT NULL REFERENCES ui26_profile_routes(route_id),
 hermes_profile TEXT NOT NULL,
 parent_sid TEXT,
 created_at REAL NOT NULL
);
CREATE TABLE ui26_profile_turns (
 operation_id TEXT PRIMARY KEY,
 principal TEXT NOT NULL,
 core_profile TEXT NOT NULL,
 request_key TEXT NOT NULL,
 fingerprint TEXT NOT NULL,
 route_id TEXT NOT NULL REFERENCES ui26_profile_routes(route_id),
 claims_json TEXT NOT NULL,
 state TEXT NOT NULL CHECK(state IN ('issued','admitted','completed','unknown','invalidated')),
 result_ref TEXT,
 UNIQUE(principal,core_profile,request_key)
);
