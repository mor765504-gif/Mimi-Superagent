-- Complete normalized context request commitment (operation, payload, CAS, binding).
-- Existing events lack the original request: never backfill from current rows.
-- Keep only a digest so forgotten plaintext is not retained in replay metadata.
ALTER TABLE context_events ADD COLUMN request_digest TEXT
  CHECK (request_digest IS NULL OR
         (length(request_digest) = 64 AND request_digest NOT GLOB '*[^0-9a-f]*'));
