-- Owner credential feedback only; official source rows remain unchanged.
BEGIN;
CREATE TABLE IF NOT EXISTS personal_item_states (
 target_kind text NOT NULL CHECK(target_kind IN ('assignment','task')),
 target_id uuid NOT NULL,
 personal_status text NOT NULL CHECK(personal_status IN ('active','completed','paused','not_mine')),
 planned_at timestamptz,
 revision bigint NOT NULL CHECK(revision>0),
 actor text NOT NULL CHECK(actor='owner_credential'),
 updated_at timestamptz NOT NULL DEFAULT now(),
 PRIMARY KEY(target_kind,target_id)
);
CREATE TABLE IF NOT EXISTS feedback_events (
 idempotency_key uuid PRIMARY KEY,
 target_kind text NOT NULL CHECK(target_kind IN ('assignment','task')),
 target_id uuid NOT NULL,
 request_hash text NOT NULL,
 action text NOT NULL CHECK(action IN ('complete','pause','not_mine','restore','plan')),
 expected_revision bigint NOT NULL CHECK(expected_revision>=0),
 actor text NOT NULL CHECK(actor='owner_credential'),
 result jsonb NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now()
);
-- IMMUTABILITY AND PRIVILEGES:
CREATE OR REPLACE FUNCTION personal_feedback_reject_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 RAISE EXCEPTION 'Feedback events are immutable';
END $$;
DROP TRIGGER IF EXISTS feedback_events_immutable ON feedback_events;
CREATE TRIGGER feedback_events_immutable BEFORE UPDATE OR DELETE ON feedback_events
 FOR EACH ROW EXECUTE FUNCTION personal_feedback_reject_mutation();
REVOKE ALL ON personal_item_states,feedback_events FROM PUBLIC;
DO $$
DECLARE role_name text;
BEGIN
 FOREACH role_name IN ARRAY ARRAY['assisthub_intelligence','assisthub_shadow_query'] LOOP
  IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname=role_name) THEN
   EXECUTE format('REVOKE ALL ON personal_item_states,feedback_events FROM %I',role_name);
   EXECUTE format('GRANT SELECT ON personal_item_states,feedback_events TO %I',role_name);
  END IF;
 END LOOP;
 IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='assisthub_feedback') THEN
  REVOKE ALL ON personal_item_states,feedback_events FROM assisthub_feedback;
  GRANT SELECT,INSERT,UPDATE ON personal_item_states TO assisthub_feedback;
  GRANT SELECT,INSERT ON feedback_events TO assisthub_feedback;
  REVOKE INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER ON assignments,courses,sources,tasks,task_intelligence,wa_messages,wa_chats,announcements FROM assisthub_feedback;
  GRANT SELECT ON assignments,courses,sources,tasks,task_intelligence,wa_messages,wa_chats,announcements TO assisthub_feedback;
 END IF;
END $$;
COMMIT;
