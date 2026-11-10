"""Persist approval events in the same transaction as their Core source."""

def install_approval_locked(conn):
    conn.execute('CREATE TABLE IF NOT EXISTS mimi_inbox_approval_pending (event_id INTEGER PRIMARY KEY AUTOINCREMENT, approval_id TEXT NOT NULL, version INTEGER NOT NULL, principal TEXT NOT NULL, profile TEXT NOT NULL, session_id TEXT NOT NULL, seat_id TEXT NOT NULL, generation INTEGER NOT NULL, delivered INTEGER NOT NULL DEFAULT 0, UNIQUE(approval_id,version))')
    select = """INSERT OR IGNORE INTO mimi_inbox_approval_pending(approval_id,version,principal,profile,session_id,seat_id,generation)
        SELECT NEW.approval_id,NEW.version,NEW.principal,NEW.profile,NEW.session_id,r.bot_id,r.authorization_generation
        FROM ui26_profile_routes r WHERE r.principal=NEW.principal AND r.core_profile=NEW.profile
        AND r.effective_native_sid=NEW.session_id AND r.state='active' AND r.hermes_profile='default';"""
    conn.execute('CREATE TRIGGER IF NOT EXISTS mimi_inbox_approval_insert AFTER INSERT ON ui26_approvals BEGIN '+select+' END')
    conn.execute('CREATE TRIGGER IF NOT EXISTS mimi_inbox_approval_update AFTER UPDATE ON ui26_approvals BEGIN '+select+' END')


def install_routine_locked(conn):
    conn.execute('CREATE TABLE IF NOT EXISTS mimi_inbox_routine_pending (event_id INTEGER PRIMARY KEY AUTOINCREMENT, provider TEXT NOT NULL, job_id TEXT NOT NULL, run_id TEXT NOT NULL, principal TEXT NOT NULL, profile TEXT NOT NULL, session_id TEXT NOT NULL, seat_id TEXT NOT NULL, generation INTEGER NOT NULL, delivered INTEGER NOT NULL DEFAULT 0, UNIQUE(provider,job_id,run_id,principal,profile))')
