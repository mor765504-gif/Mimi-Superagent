"""Run as migration owner with DATABASE_URL set. No secret values are logged."""
import argparse,os,pathlib,secrets,shlex
import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict,make_conninfo

p=argparse.ArgumentParser()
p.add_argument('action',choices=['migrate','runtime-role'])
p.add_argument('--secret-file')
a=p.parse_args()
url=os.environ['DATABASE_URL']
with psycopg.connect(url) as c:
    if a.action=='migrate':
        host=conninfo_to_dict(url)['host']
        if '-pooler' in host: raise SystemExit('Use direct connection for migrations')
        migration_dir=pathlib.Path(__file__).parents[1]/'migrations'
        for migration in sorted(migration_dir.glob('*.sql')):
            c.execute(migration.read_text())
    else:
        if not a.secret_file: raise SystemExit('--secret-file required')
        dest=pathlib.Path(a.secret_file)
        if dest.exists(): raise SystemExit('Secret file already exists; preserve current credentials')
        password=secrets.token_urlsafe(36)
        role='assisthub_intelligence'
        if c.execute('SELECT 1 FROM pg_roles WHERE rolname=%s',(role,)).fetchone():
            raise SystemExit('Role already exists; do not rotate implicitly')
        c.execute(sql.SQL('CREATE ROLE {} LOGIN PASSWORD {} NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT').format(sql.Identifier(role),sql.Literal(password)))
        c.execute(sql.SQL('GRANT CONNECT ON DATABASE {} TO {}').format(sql.Identifier(c.info.dbname),sql.Identifier(role)))
        c.execute('GRANT USAGE ON SCHEMA public TO assisthub_intelligence')
        c.execute('GRANT SELECT ON sources,wa_chats,wa_messages,courses,assignments,announcements TO assisthub_intelligence')
        # Row share locks need UPDATE privileges; instead use owner-defined lock function with a fixed body.
        c.execute('''CREATE OR REPLACE FUNCTION intelligence_lock_sources() RETURNS void
          LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog,public AS $$
          BEGIN
            PERFORM 1 FROM public.sources ORDER BY id FOR SHARE;
            PERFORM 1 FROM public.wa_chats ORDER BY id FOR SHARE;
            PERFORM 1 FROM public.courses ORDER BY id FOR SHARE;
            PERFORM 1 FROM public.assignments ORDER BY id FOR SHARE;
            PERFORM 1 FROM public.wa_messages ORDER BY id FOR SHARE;
            PERFORM 1 FROM public.announcements ORDER BY id FOR SHARE;
          END $$''')
        c.execute('REVOKE ALL ON FUNCTION intelligence_lock_sources() FROM PUBLIC')
        c.execute('GRANT EXECUTE ON FUNCTION intelligence_lock_sources() TO assisthub_intelligence')
        c.execute('GRANT SELECT,INSERT,UPDATE ON ai_processing_jobs,task_intelligence,intelligence_events,tasks TO assisthub_intelligence')
        c.execute('GRANT SELECT,INSERT ON ai_extractions,task_candidates,task_evidence TO assisthub_intelligence')
        c.execute('GRANT SELECT,INSERT,UPDATE ON ai_budget_reservations TO assisthub_intelligence')
        c.execute('GRANT SELECT,INSERT ON ai_model_usage TO assisthub_intelligence')
        c.execute('GRANT SELECT ON intelligence_task_brief,intelligence_schema_migrations TO assisthub_intelligence')
        # Existing read-only query role can read the new named-query surfaces, never mutate them.
        c.execute('GRANT SELECT ON intelligence_task_brief,intelligence_current_candidates,intelligence_events,ai_processing_jobs TO assisthub_query')
        params=conninfo_to_dict(url); params.update(user=role,password=password)
        # libpq conninfo can contain spaces; environment file needs shell quoting.
        value='DATABASE_URL='+shlex.quote(make_conninfo(**params))+'\n'
        fd=os.open(dest,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,'w') as f: f.write(value)
print(a.action+' complete')
