"""Additive named-query adapter. No model calls and no external write actions."""
def intelligence_brief(conn,limit=20):
    limit=max(1,min(int(limit),100))
    with conn.transaction():
        conn.execute('SET LOCAL statement_timeout=5000')
        tasks=conn.execute('''SELECT * FROM intelligence_task_brief
          WHERE status IN ('active','confirmed','candidate')
          ORDER BY due_at NULLS LAST,id LIMIT %s''',(limit,)).fetchall()
        events=conn.execute('''SELECT id,title,starts_at,ends_at,evidence_source_ids,evidence_fact_ids,
          confidence,model,prompt_version,processed_at,input_hash FROM intelligence_events
          WHERE starts_at>=now()-interval '1 day' ORDER BY starts_at,id LIMIT %s''',(limit,)).fetchall()
        observations=conn.execute('''SELECT * FROM intelligence_current_candidates
          WHERE kind IN ('context','announcement','relationship') AND validation_status='accepted'
          ORDER BY processed_at DESC,id LIMIT %s''',(limit,)).fetchall()
        review=conn.execute('''SELECT * FROM intelligence_current_candidates
          WHERE validation_status='review' ORDER BY processed_at DESC,id LIMIT %s''',(limit,)).fetchall()
        queue=conn.execute('''SELECT status,count(*) FROM ai_processing_jobs GROUP BY status''').fetchall()
    return {'available':True,'tasks':tasks,'events':events,'observations':observations,
            'needs_review':review,'processing':queue,'outbound_actions_enabled':False}
