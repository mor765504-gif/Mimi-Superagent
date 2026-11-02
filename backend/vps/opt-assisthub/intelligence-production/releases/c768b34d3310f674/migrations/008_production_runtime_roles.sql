-- Permission-only production shadow profile. Run as owner after 002..007.
-- Both roles must already exist; this file never creates/rotates credentials.
-- Runtime must not own these tables or inherit an owner/writer role.
BEGIN;
REVOKE ALL ON ai_processing_jobs,ai_extractions,task_candidates,task_evidence,
 task_intelligence,intelligence_events,tasks,intelligence_task_brief,
 intelligence_current_candidates FROM assisthub_intelligence;
REVOKE INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER
 ON sources,wa_chats,wa_messages,courses,assignments,announcements
 FROM assisthub_intelligence;
GRANT USAGE ON SCHEMA public TO assisthub_intelligence;
GRANT SELECT ON sources,wa_chats,wa_messages,courses,assignments,announcements,
 intelligence_schema_migrations TO assisthub_intelligence;
REVOKE ALL ON ai_budget_reservations,ai_model_usage,ai_shadow_results,
 ai_shadow_queue,ai_shadow_queue_settings FROM assisthub_intelligence;
GRANT SELECT,INSERT,UPDATE ON ai_budget_reservations,ai_shadow_queue TO assisthub_intelligence;
GRANT SELECT,INSERT ON ai_model_usage,ai_shadow_results TO assisthub_intelligence;
GRANT SELECT ON ai_shadow_queue_settings TO assisthub_intelligence;
-- The existing API keeps its existing base-table named queries. Unfiltered
-- intelligence/ledger/shadow payloads are not a query-role public surface.
REVOKE ALL ON ai_processing_jobs,ai_extractions,task_candidates,task_intelligence,
 intelligence_events,intelligence_task_brief,intelligence_current_candidates,
 ai_budget_reservations,ai_model_usage,ai_shadow_results,ai_shadow_queue,
 ai_shadow_queue_settings,intelligence_schema_migrations FROM assisthub_query;
REVOKE ALL ON ai_processing_jobs,ai_extractions,task_candidates,task_intelligence,
 intelligence_events,intelligence_task_brief,intelligence_current_candidates,
 ai_budget_reservations,ai_model_usage,ai_shadow_results,ai_shadow_queue,
 ai_shadow_queue_settings,intelligence_schema_migrations FROM PUBLIC;
-- Dedicated server-internal enrichment reader; never a friend/shared login.
-- Root creates its credential separately. Existing base query role stays unchanged.
DO $$ BEGIN
 IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname='assisthub_shadow_query') THEN
  GRANT USAGE ON SCHEMA public TO assisthub_shadow_query;
  REVOKE CREATE ON SCHEMA public FROM assisthub_shadow_query;
  REVOKE ALL ON sources,wa_chats,wa_messages,courses,assignments,announcements,
   ai_shadow_queue,ai_shadow_results,ai_budget_reservations,
   intelligence_schema_migrations FROM assisthub_shadow_query;
  GRANT SELECT ON sources,wa_chats,wa_messages,courses,assignments,announcements,
   ai_shadow_queue,ai_shadow_results,ai_budget_reservations,
   intelligence_schema_migrations TO assisthub_shadow_query;
 END IF;
END $$;
COMMIT;
