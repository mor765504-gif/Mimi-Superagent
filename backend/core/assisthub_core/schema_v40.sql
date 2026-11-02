-- Proposed v40: only trusted same-Store creation can establish new-job provenance.
CREATE TABLE schedule_native_admissions (
 job_id INTEGER NOT NULL PRIMARY KEY REFERENCES jobs(id) ON DELETE RESTRICT,
 reminder_key TEXT NOT NULL UNIQUE, event_id TEXT NOT NULL, event_version INTEGER NOT NULL CHECK(event_version > 0),
 selector TEXT NOT NULL, customer TEXT NOT NULL, principal TEXT NOT NULL, session TEXT NOT NULL,
 generation INTEGER NOT NULL CHECK(typeof(generation)='integer' AND generation>0),
 channel TEXT NOT NULL, channel_id TEXT NOT NULL, native_task TEXT NOT NULL,
 state TEXT NOT NULL CHECK(state IN ('new','dispatch_started','reserved')),
 attempt_id TEXT,
 CHECK((state='new' AND attempt_id IS NULL) OR (state IN ('dispatch_started','reserved') AND attempt_id IS NOT NULL))
);
CREATE TRIGGER schedule_admission_identity_immutable BEFORE UPDATE ON schedule_native_admissions
WHEN NEW.job_id!=OLD.job_id OR NEW.reminder_key!=OLD.reminder_key OR NEW.event_id!=OLD.event_id
 OR NEW.event_version!=OLD.event_version OR NEW.selector!=OLD.selector OR NEW.customer!=OLD.customer
 OR NEW.principal!=OLD.principal OR NEW.session!=OLD.session OR NEW.generation!=OLD.generation
 OR NEW.channel!=OLD.channel OR NEW.channel_id!=OLD.channel_id OR NEW.native_task!=OLD.native_task
BEGIN SELECT RAISE(ABORT,'admission identity immutable'); END;
CREATE TRIGGER schedule_admission_no_delete BEFORE DELETE ON schedule_native_admissions
BEGIN SELECT RAISE(ABORT,'admission immutable'); END;
CREATE TRIGGER schedule_admission_no_replace BEFORE INSERT ON schedule_native_admissions
WHEN EXISTS(SELECT 1 FROM schedule_native_admissions WHERE job_id=NEW.job_id OR reminder_key=NEW.reminder_key)
BEGIN SELECT RAISE(ABORT,'admission immutable'); END;
