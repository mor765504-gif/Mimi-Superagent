"""Core-only travel commands. All job writes reuse canonical jobs/attempt leases.

The local socket is a trusted service-group boundary. Identity is server-bound,
never read from MCP arguments. Gateway ingress is a separate authenticated path.
"""
import hashlib
import uuid
from datetime import datetime,timedelta,timezone
from .contracts import TravelError,require,instant,integer,normalize_query,validate_offer,QueryContext,PROVIDER_STATUSES,freshness
from .repository import transaction,dumps,loads

def uid(): return uuid.uuid4().hex

class TravelService:
    def __init__(self,store,owner,chat,clock=None,allow_synthetic=False):
        self.store=store; self.owner=owner; self.chat=chat
        self.clock=clock or (lambda:datetime.now(timezone.utc)); self.allow_synthetic=allow_synthetic
    def call(self,operation,args):
        require(bool(self.owner) and bool(self.chat),'frugal_identity_unconfigured')
        require(isinstance(args,dict) and 'owner' not in args,'untrusted_owner')
        require(not any(k.startswith('_') for k in args),'internal_argument_denied')
        args=dict(args)
        method=getattr(self,'op_'+operation,None); require(method is not None,'unknown_travel_operation')
        if operation in ('register_material','record_public_promotions'):
            if operation=='register_material':self.identity(args)
            require(isinstance(args.get('content'),str) and len(args['content'].encode())<=2000000,'invalid_material_content')
            args=dict(args,_blob=self.store.put_blob(args['content'].encode(),'text/plain'))
        material_binding=None
        if operation in ('resolve_material','register_turn','import_promotion'):
            from pathlib import Path
            with transaction(self.store) as conn:
                row=conn.execute('SELECT * FROM travel_materials WHERE id=? AND owner=?',(args.get('material_ref'),self.owner)).fetchone()
                require(row is not None,'material_unavailable')
                material_binding=dict(row)
            content=(Path(self.store.blob_dir)/material_binding['blob_sha']).read_text()
            args['_material']={'material_ref':material_binding['id'],'kind':material_binding['kind'],'content':content}
        # Import authorization binds content to the original turn, including the
        # plugin's single-URL derivation. Blob I/O stays outside the writer lock.
        turn_binding=None; source_binding=None; turn_content=None
        import_request=(operation=='import_promotion' or operation in ('register_ingress','authorize_tool') and args.get('tool')=='import_travel_offer')
        if import_request:
            with transaction(self.store) as conn:
                message=args.get('message_id') if operation=='register_ingress' else None
                if message is None:
                    public=args.get('arguments',args)
                    ingress=conn.execute('SELECT message_id FROM travel_ingress WHERE id=? AND owner=? AND operation=?',(public.get('request_key'),self.owner,'import_travel_offer')).fetchone()
                    message=ingress[0] if ingress else None
                turn=conn.execute("SELECT * FROM travel_ingress WHERE owner=? AND operation='turn' AND message_id=?",(self.owner,message)).fetchone()
                if turn:
                    turn_binding=dict(turn)
                    source=conn.execute('SELECT * FROM travel_materials WHERE id=? AND owner=?',(loads(turn['payload_json'])['material_ref'],self.owner)).fetchone()
                    require(source is not None,'material_unavailable');source_binding=dict(source)
            if source_binding:
                if material_binding and source_binding['blob_sha']==material_binding['blob_sha']:
                    turn_content=args['_material']['content']
                else:
                    from pathlib import Path
                    turn_content=(Path(self.store.blob_dir)/source_binding['blob_sha']).read_text()
        with transaction(self.store) as conn:
            self.conn=conn; self.now=self.clock(); self.ts=self.now.isoformat()
            self.turn_content=turn_content
            if turn_binding:
                turn=conn.execute('SELECT * FROM travel_ingress WHERE id=?',(turn_binding['id'],)).fetchone()
                source=conn.execute('SELECT * FROM travel_materials WHERE id=?',(source_binding['id'],)).fetchone()
                require(turn is not None and dict(turn)==turn_binding and source is not None and dict(source)==source_binding,'material_binding_changed')
            if material_binding is not None:
                row=conn.execute('SELECT * FROM travel_materials WHERE id=? AND owner=?',(args.get('material_ref'),self.owner)).fetchone()
                require(row is not None and dict(row)==material_binding,'material_binding_changed')
            return method(args)
    def comparison(self,cid):
        row=self.conn.execute('SELECT * FROM travel_comparisons WHERE id=? AND owner=?',(cid,self.owner)).fetchone()
        require(row is not None,'comparison_unavailable'); return row
    def cached(self,operation,a):
        key=a.get('request_key'); require(isinstance(key,str) and 0<len(key)<=256,'request_key_required')
        row=self.conn.execute('SELECT response_json FROM travel_requests WHERE owner=? AND operation=? AND request_key=?',(self.owner,operation,key)).fetchone()
        return loads(row[0]) if row else None
    def cache(self,operation,a,result):
        self.conn.execute('INSERT INTO travel_requests VALUES (?,?,?,?)',(self.owner,operation,a['request_key'],dumps(result))); return result
    def enqueue(self,cid,payload):
        cur=self.conn.execute("INSERT INTO jobs(kind,dedupe_key,input_version,payload_json,state,attempts,max_attempts,run_after,updated_at) VALUES (?,?, '1',?,'queued',0,5,?,?)",('travel', 'travel:'+cid,dumps(payload),self.ts,self.ts))
        return cur.lastrowid
    def op_start_comparison(self,a):
        self.authorize_write('compare_flights',a)
        require(set(a)<={'query','request_key'},'invalid_arguments')
        return self.create_comparison(a)
    def create_comparison(self,a):
        # Internal only: callers authorize either ingress or the current due watch.
        old=self.cached('compare',a)
        if old: return self.op_read_comparison({'comparison_id':old['comparison_id']})
        raw=dict(a['query'])
        if not raw.get('provider_scope'):
            import os
            raw['provider_scope']=[p.strip() for p in os.environ.get('FRUGAL_ENABLED_PROVIDERS','').split(',') if p.strip()]
        q=normalize_query(raw,QueryContext(self.now))
        cid=uid(); job=self.enqueue(cid,{'comparison_id':cid,'owner':self.owner})
        coverage={p:{'provider_id':p,'status':'queued'} for p in q['provider_scope']}
        self.conn.execute('INSERT INTO travel_comparisons VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            (cid,self.owner,'frugal',a['request_key'],dumps(q),'queued',1,None,job,dumps(coverage),self.ts,self.ts,a.get('watch_id'),a.get('watch_version')))
        self.cache('compare',a,{'comparison_id':cid})
        return self.op_read_comparison({'comparison_id':cid})
    def watch_current(self,c):
        if not c['watch_id']: return True
        w=self.watch(c['watch_id'])
        return w['status']=='active' and w['version']==c['watch_version'] and instant(w['expires_at'])>self.now
    def invalidate_watch_jobs(self):
        rows=self.conn.execute("SELECT c.* FROM travel_comparisons c JOIN jobs j ON j.id=c.job_id WHERE c.owner=? AND c.watch_id IS NOT NULL AND j.state IN ('queued','leased')",(self.owner,)).fetchall()
        for c in rows:
            if not self.watch_current(c):
                self.conn.execute("UPDATE jobs SET state='failed',last_error='stale_watch',lease_until=NULL,updated_at=? WHERE id=?",(self.ts,c['job_id']))
                self.conn.execute("UPDATE travel_comparisons SET status='cancelled',revision=revision+1,updated_at=? WHERE id=?",(self.ts,c['id']))
                self.conn.execute('DELETE FROM travel_resources WHERE comparison_id=?',(c['id'],))
    def op_lease_job(self,a):
        self.invalidate_watch_jobs()
        # Global comparison slot includes interactive and due work across all processes.
        active=self.conn.execute("SELECT 1 FROM jobs WHERE kind='travel' AND state='leased' AND lease_until>?",(self.ts,)).fetchone()
        if active: return None
        if a.get('comparison_id'): c=self.comparison(a['comparison_id'])
        else:
            c=self.conn.execute("SELECT c.* FROM travel_comparisons c JOIN jobs j ON j.id=c.job_id WHERE c.owner=? AND j.attempts<j.max_attempts AND (j.state='queued' OR (j.state='leased' AND j.lease_until<=?)) ORDER BY j.id LIMIT 1",(self.owner,self.ts)).fetchone()
            if c is None: return None
        j=self.conn.execute('SELECT * FROM jobs WHERE id=?',(c['job_id'],)).fetchone()
        if j['state'] not in ('queued','leased') or j['attempts']>=j['max_attempts']: return None
        attempt=uid(); until=(self.now+timedelta(seconds=210)).isoformat()
        self.conn.execute("UPDATE jobs SET state='leased',attempt_id=?,attempts=attempts+1,lease_until=?,updated_at=? WHERE id=?",(attempt,until,self.ts,j['id']))
        self.conn.execute("UPDATE travel_comparisons SET latest_attempt_id=?,status='running',revision=revision+1,updated_at=? WHERE id=?",(attempt,self.ts,c['id']))
        payload=loads(j['payload_json'])
        return {'job_operation':payload.get('operation','search'),'job_arguments':payload.get('arguments'),'comparison_id':c['id'],'job_id':j['id'],'attempt_id':attempt,'lease_until':until,'expected_revision':c['revision']+1,'query':loads(c['query_json'])}
    def fence(self,a,check_revision=True):
        c=self.comparison(a['comparison_id'])
        require(self.watch_current(c),'stale_watch')
        j=self.conn.execute('SELECT * FROM jobs WHERE id=?',(c['job_id'],)).fetchone()
        require(j['state']=='leased' and j['attempt_id']==a.get('attempt_id')==c['latest_attempt_id'] and instant(j['lease_until'])>self.now,'stale_attempt')
        if check_revision: require(a.get('expected_revision')==c['revision'],'version_conflict')
        return c
    def op_acquire_resource(self,a):
        self.fence(a,False); resource=a['resource']; require(resource=='browser' or resource.startswith('source:') or resource in ('http:0','http:1'),'invalid_resource')
        row=self.conn.execute('SELECT * FROM travel_resources WHERE resource=?',(resource,)).fetchone()
        if row and instant(row['lease_until'])>self.now: return {'acquired':False}
        # Resource expires no earlier than job; bounded worker must close child before lease loss.
        c=self.comparison(a['comparison_id']); j=self.conn.execute('SELECT lease_until FROM jobs WHERE id=?',(c['job_id'],)).fetchone()
        self.conn.execute('INSERT OR REPLACE INTO travel_resources VALUES (?,?,?,?)',(resource,c['id'],a['attempt_id'],j[0]))
        return {'acquired':True,'resource':resource}
    def op_release_resource(self,a):
        self.conn.execute('DELETE FROM travel_resources WHERE resource=? AND comparison_id=? AND attempt_id=?',(a['resource'],a['comparison_id'],a['attempt_id']))
        return {'released':True}
    def current_promotions(self,cid):
        # A comparison-specific rule supersedes its global fallback, but never
        # another comparison's rule. Newest version wins within the chosen scope.
        rows=self.conn.execute('SELECT comparison_id,snapshot_json FROM travel_promotions WHERE owner=? AND (comparison_id=? OR comparison_id IS NULL) ORDER BY version',(self.owner,cid))
        global_rules={};local_rules={}
        for row in rows:
            rule=loads(row['snapshot_json'])
            target=global_rules if row['comparison_id'] is None else local_rules
            target[rule['rule_id']]=rule
        global_rules.update(local_rules)
        return [global_rules[key] for key in sorted(global_rules)]
    def op_record_provider_result(self,a):
        c=self.fence(a); provider=a['provider_id']; status=a['status']; require(status in PROVIDER_STATUSES,'invalid_provider_status')
        q=loads(c['query_json']); require(provider in q['provider_scope'],'provider_out_of_scope')
        offers=a.get('offers',[]); require(isinstance(offers,list),'invalid_offers')
        require(status!='success' or bool(offers),'empty_success_forbidden')
        for raw in offers:
            o=validate_offer(raw); require(o['provider_id']==provider,'provider_mismatch')
            require(self.allow_synthetic or not o.get('synthetic') and not o['evidence_ref'].startswith('synthetic:'),'synthetic_production_forbidden')
            oid=o.get('offer_id') or uid()
            if not oid.startswith(provider+':'): oid=provider+':'+oid
            latest=self.conn.execute('SELECT max(version) FROM travel_offers WHERE comparison_id=? AND offer_id=?',(c['id'],oid)).fetchone()[0] or 0
            if latest and 'expected_offer_version' in a: require(a['expected_offer_version']==latest,'offer_version_conflict')
            o.update(offer_id=oid,version=latest+1)
            from .pricing import price_offer
            rules=self.current_promotions(c['id'])
            o['pricing']=price_offer(o,rules,{}, {'now':self.now})
            self.conn.execute('INSERT INTO travel_offers VALUES (?,?,?,?,?)',(c['id'],oid,latest+1,dumps(o),o['observed_at']))
        coverage=loads(c['coverage_json']); coverage[provider]={k:a[k] for k in ('provider_id','status','reason','source_group','elapsed_ms','bytes','provider_version','combinations','unsearched_combinations') if k in a}
        coverage[provider]['searched_at']=self.ts
        self.conn.execute('UPDATE travel_comparisons SET coverage_json=?,revision=revision+1,updated_at=? WHERE id=?',(dumps(coverage),self.ts,c['id']))
        return {'revision':c['revision']+1,'accepted':True}
    def op_finish_job(self,a):
        c=self.fence(a); coverage=loads(c['coverage_json'])
        for entry in coverage.values():
            if entry['status']=='queued': entry.update(status='budget_exhausted',reason='unfinished_at_budget')
        statuses=[s['status'] for s in coverage.values()]
        truncated=bool(loads(c['query_json']).get('unsearched_combinations')) or any(s.get('unsearched_combinations') or any(r['status'] not in ('success','no_inventory','filtered_out') for r in s.get('combinations',[])) for s in coverage.values())
        status='complete' if statuses and not truncated and all(s in ('success','no_inventory','filtered_out') for s in statuses) else 'partial'
        self.conn.execute("UPDATE jobs SET state='done',lease_until=NULL,result_json=?,updated_at=? WHERE id=?",(dumps({'status':status}),self.ts,c['job_id']))
        self.conn.execute('UPDATE travel_comparisons SET status=?,coverage_json=?,revision=revision+1,updated_at=? WHERE id=?',(status,dumps(coverage),self.ts,c['id']))
        self.conn.execute('DELETE FROM travel_resources WHERE comparison_id=? AND attempt_id=?',(c['id'],a['attempt_id']))
        return {'status':status,'revision':c['revision']+1}
    def op_read_comparison(self,a):
        cid=a.get('comparison_id')
        if cid: c=self.comparison(cid)
        else:
            c=self.conn.execute('SELECT * FROM travel_comparisons WHERE owner=? ORDER BY created_at DESC,rowid DESC LIMIT 1',(self.owner,)).fetchone()
            if c is None: return {'status':'missing','offers':[]}
        rows=self.conn.execute('SELECT snapshot_json FROM travel_offers o WHERE comparison_id=? AND version=(SELECT max(version) FROM travel_offers n WHERE n.comparison_id=o.comparison_id AND n.offer_id=o.offer_id)',(c['id'],)).fetchall()
        offers=[loads(r[0]) for r in rows]
        for o in offers: o['freshness']=freshness(o,self.now)
        sources=list(loads(c['coverage_json']).values()); successes=[s for s in sources if s['status']=='success']
        coverage={'planned':len(sources),'success':len(successes),'no_inventory':sum(s['status']=='no_inventory' for s in sources),
                  'failed':sum(s['status'] not in ('success','no_inventory','not_requested','queued','budget_exhausted','filtered_out') for s in sources),
                  'budget_exhausted':sum(s['status']=='budget_exhausted' for s in sources),'link_only':sum(s.get('link_only',False) for s in sources),
                  'independent_source_groups_succeeded':len({s.get('source_group',s['provider_id']) for s in successes}),'sources':sources}
        from .ranking import rank_offers
        promotions=self.current_promotions(c['id'])
        ranked=rank_offers(offers,loads(c['query_json']),{'now':self.now,'promotions':promotions})
        # Current presentation is repriced; the SQL snapshots/history remain immutable.
        current={o['offer_id']:o for tier in ('eligible','conditional','alternatives','historical') for o in ranked[tier]}
        offers=[current[o['offer_id']] for o in offers]
        promo_record=self.conn.execute("SELECT response_json FROM travel_requests WHERE owner=? AND operation='comparison_promotions' AND request_key=?",(self.owner,c['id'])).fetchone()
        promo_data=loads(promo_record[0]) if promo_record else {'status':'not_requested'}
        promotions=self.current_promotions(c['id'])
        result={'promotion_coverage':{k:v for k,v in promo_data.items() if k in ('status','reason','source_url','observed_at')},'promotions':promotions,'comparison_id':c['id'],'revision':c['revision'],'status':c['status'],'parsed_query':loads(c['query_json']),
                'offers':offers,'coverage':coverage,'missing_inputs':[],'warnings':[],'expires_at':min((o['freshness']['valid_until'] for o in offers),default=None),
                'updated_at':c['updated_at'],'watch_id':c['watch_id'],'watch_version':c['watch_version'],'ranked':ranked}
        view=a.get('view','summary');result['view']=view
        if view=='history':result['history']=[loads(r[0]) for r in self.conn.execute('SELECT snapshot_json FROM travel_offers WHERE comparison_id=? ORDER BY offer_id,version',(c['id'],))]
        if view=='promotions':result['promotions']=self.current_promotions(c['id'])
        if view=='sources':result['sources']=sources
        return result
    def watch(self,wid):
        row=self.conn.execute('SELECT * FROM travel_watches WHERE id=? AND owner=?',(wid,self.owner)).fetchone()
        require(row is not None,'watch_unavailable');return row
    def watch_result(self,w):
        data=loads(w['snapshot_json'])
        return {'watch_id':w['id'],'version':w['version'],'status':w['status'],'next_check_at':w['next_check_at'],
                'condition':data['condition'],'applied':True,'receipt_id':data['receipt_id']}
    def validate_watch(self,data):
        from zoneinfo import ZoneInfo
        condition=data['condition'];schedule=data['schedule']
        require(isinstance(condition,dict) and set(condition)<= {'currency','below_minor','renotify_minor','renotify_percent','allow_conditional'},'invalid_condition')
        integer(condition.get('below_minor'),'threshold',1)
        require(type(condition.get('allow_conditional',False)) is bool,'invalid_allow_conditional')
        require(condition.get('currency')==data['query']['preferred_currency'],'watch_currency_mismatch')
        if condition.get('renotify_minor') is not None: integer(condition['renotify_minor'],'renotify_minor',1)
        if condition.get('renotify_percent') is not None: integer(condition['renotify_percent'],'renotify_percent',1)
        require(isinstance(schedule,dict) and set(schedule)<= {'interval_hours','quiet_hours','timezone'},'invalid_schedule')
        integer(schedule.get('interval_hours'),'interval_hours',1)
        require(schedule['interval_hours']<=168,'interval_too_long')
        for span in schedule.get('quiet_hours',[]):
            require(isinstance(span,list) and len(span)==2 and all(type(n) is int and 0<=n<=23 for n in span),'invalid_quiet_hours')
        try: zone=ZoneInfo(schedule.get('timezone',data['query']['user_timezone']))
        except (KeyError,ValueError): raise TravelError('invalid_timezone') from None
        expiry=instant(data['expires_at'])
        departure=datetime.fromisoformat(min(data['query']['outbound_dates'])).replace(tzinfo=zone)
        data['expires_at']=min(expiry,departure).isoformat()
        require(instant(data['expires_at'])>self.now,'watch_expired')
    def op_manage_watch(self,a):
        operation=a.get('operation');require(operation in ('create','update','pause','resume','cancel','list'),'invalid_watch_operation')
        if operation=='list': return {'watches':[self.watch_result(w) for w in self.conn.execute('SELECT * FROM travel_watches WHERE owner=? ORDER BY created_at',(self.owner,))]}
        self.authorize_write('manage_flight_watch',a)
        old=self.cached('watch:'+operation,a)
        if old: return old
        if operation=='create':
            require(all(a.get(k) is not None for k in ('comparison_id','condition','schedule','expires_at')),'missing_watch_fields')
            c=self.comparison(a['comparison_id']);wid=uid()
            data={'query':loads(c['query_json']),'condition':a['condition'],'schedule':a['schedule'],'expires_at':a['expires_at'],'receipt_id':uid(),'notification_chat':self.chat}
            self.validate_watch(data)
            self.conn.execute('INSERT INTO travel_watches VALUES (?,?,?,?,?,?,?,?,?,?)',(wid,self.owner,1,'active',dumps(data),self.ts,data['expires_at'],None,self.ts,self.ts))
        else:
            require(a.get('watch_id') and type(a.get('expected_version')) is int,'watch_version_required')
            w=self.watch(a['watch_id']);wid=w['id'];require(w['version']==a['expected_version'],'watch_version_conflict')
            data=loads(w['snapshot_json']);status=w['status']
            require(status not in ('cancelled','expired'),'watch_terminal')
            if operation=='update':
                require(any(k in a for k in ('condition','schedule','expires_at')),'watch_change_required')
                for k in ('condition','schedule','expires_at'):
                    if k in a: data[k]=a[k]
            else: status={'pause':'paused','resume':'active','cancel':'cancelled'}[operation]
            if status!='cancelled': self.validate_watch(data)
            data['receipt_id']=uid()
            self.conn.execute('UPDATE travel_watches SET version=version+1,status=?,snapshot_json=?,next_check_at=?,expires_at=?,updated_at=? WHERE id=?',
                (status,dumps(data),self.ts if status=='active' else None,data['expires_at'],self.ts,wid))
        self.invalidate_watch_jobs()
        result=self.watch_result(self.watch(wid));return self.cache('watch:'+operation,a,result)
    def op_due_watches(self,a):
        count=a.get('max_jobs',1);integer(count,'max_jobs',1);require(count<=10,'too_many_jobs')
        self.conn.execute("UPDATE travel_watches SET status='expired',version=version+1,next_check_at=NULL WHERE owner=? AND status IN ('active','paused') AND expires_at<=?",(self.owner,self.ts))
        self.invalidate_watch_jobs()
        watches=self.conn.execute("SELECT * FROM travel_watches WHERE owner=? AND status='active' AND next_check_at<=? ORDER BY next_check_at LIMIT ?",(self.owner,self.ts,count)).fetchall()
        results=[]
        for w in watches:
            # Do not enqueue again while a prior observation is still pending/recoverable.
            pending=self.conn.execute("SELECT 1 FROM travel_comparisons c JOIN jobs j ON j.id=c.job_id WHERE c.watch_id=? AND j.state IN ('queued','leased')",(w['id'],)).fetchone()
            if pending: continue
            data=loads(w['snapshot_json']);key='watch:%s:%s:%s'%(w['id'],w['version'],w['next_check_at'])
            current=self.watch(w['id'])
            require(current['status']=='active' and current['version']==w['version'] and instant(current['expires_at'])>self.now and instant(current['next_check_at'])<=self.now,'stale_watch')
            c=self.create_comparison({'query':data['query'],'request_key':key,'watch_id':w['id'],'watch_version':w['version']})
            results.append(c)
            self.conn.execute('UPDATE travel_watches SET next_check_at=?,updated_at=? WHERE id=?',((self.now+timedelta(hours=data['schedule']['interval_hours'])).isoformat(),self.ts,w['id']))
        return results
    def op_watch_candidate(self,a):
        from .ranking import constraint_failures
        from .pricing import price_offer
        from zoneinfo import ZoneInfo
        w=self.watch(a['watch_id']);data=loads(w['snapshot_json']);o=validate_offer(a['offer'])
        version=a.get('watch_version',a.get('version'));require(version==w['version'],'watch_version_conflict')
        if w['status']!='active' or instant(w['expires_at'])<=self.now: return {'notify':False,'reason':'watch_inactive'}
        cid=a.get('comparison_id')
        if cid:
            self.comparison(cid)
            latest=self.conn.execute('SELECT version,snapshot_json FROM travel_offers WHERE comparison_id=? AND offer_id=? ORDER BY version DESC LIMIT 1',(cid,o['offer_id'])).fetchone()
            require(latest is not None and latest['version']==o.get('version'),'offer_version_conflict')
            o=validate_offer(loads(latest['snapshot_json']))
        failed,missing=constraint_failures(o,data['query'])
        if failed or missing or freshness(o,self.now)['status']!='fresh': return {'notify':False,'reason':'incomparable_or_stale'}
        p=price_offer(o,self.current_promotions(cid),{}, {'now':self.now});price=p['cash_due_now_estimate'];condition=data['condition']
        o['pricing']=p
        if price is None or o.get('eligibility')!='confirmed' or o['currency']!=condition['currency']:
            return {'notify':False,'reason':'condition_not_met'}
        kind='confirmed_price';assumptions=[];selected=p['selected_rule_versions']
        if price>=condition['below_minor']:
            scenarios=p['conditional_scenarios'] if condition.get('allow_conditional') is True else []
            if not scenarios or scenarios[0]['cash_due_now_estimate']>=condition['below_minor']:return {'notify':False,'reason':'condition_not_met'}
            scenario=scenarios[0];price=scenario['cash_due_now_estimate'];kind='conditional_opportunity';assumptions=scenario['assumptions'];selected=scenario['selected_rule_versions']
        binding={'notification_kind':kind,'assumptions':assumptions,'selected_rule_versions':selected}
        local=self.now.astimezone(ZoneInfo(data['schedule'].get('timezone',data['query']['user_timezone'])))
        for start,end in data['schedule'].get('quiet_hours',[]):
            if (start<=local.hour<end) if start<end else (local.hour>=start or local.hour<end): return {'notify':False,'reason':'quiet_hours'}
        # A pending/unknown send holds the baseline until explicit reconciliation.
        unresolved=self.conn.execute("SELECT 1 FROM travel_deliveries WHERE watch_id=? AND status IN ('pending','unknown') AND id!=?",(w['id'],a.get('_delivery_id',''))).fetchone()
        if unresolved: return {'notify':False,'reason':'delivery_needs_reconciliation'}
        baseline=loads(w['baseline_json'])
        if baseline and baseline.get('notification_kind','confirmed_price')==kind and baseline.get('assumptions',[])==assumptions:
            from decimal import Decimal,ROUND_CEILING
            relative=int((Decimal(baseline['price'])*Decimal(condition.get('renotify_percent',3))/100).to_integral_value(rounding=ROUND_CEILING))
            absolute=condition.get('renotify_minor',3000 if o['currency']=='CNY' else 0)
            if baseline['price']-price<max(absolute,relative): return {'notify':False,'reason':'no_material_drop'}
        event='watch:'+hashlib.sha256(dumps([w['id'],w['version'],o['offer_id'],o.get('version',1),o['observed_at'],condition,price,binding]).encode()).hexdigest()
        return dict(binding,notify=True,**{'watch_id':w['id'],'watch_version':w['version'],'revision':o.get('version',1),'event_key':event,
                'price':price,'currency':o['currency'],'offer':o,'comparison_id':a.get('comparison_id'),'condition':condition})
    def op_claim_delivery(self,a):
        event=a.get('event_key');require(isinstance(event,str) and event,'event_key_required')
        old=self.conn.execute('SELECT * FROM travel_deliveries WHERE event_key=?',(event,)).fetchone()
        if old: return {'claimed':False,'status':old['status'],'delivery_id':old['id']}
        if a.get('watch_id'):
            candidate=self.op_watch_candidate(dict(a,version=a.get('watch_version')))
            require(candidate.get('notify') and candidate['event_key']==event,'watch_send_rejected')
            require(all(a.get(k)==candidate[k] for k in ('price','notification_kind','assumptions','selected_rule_versions')),'notification_binding_mismatch')
            a=candidate
        else:
            c=self.comparison(a['comparison_id']);require(a['revision']==c['revision'],'card_version_conflict')
            busy=self.conn.execute("SELECT * FROM travel_deliveries WHERE comparison_id=? AND watch_id IS NULL ORDER BY revision DESC LIMIT 1",(c['id'],)).fetchone()
            if busy and (busy['revision']>=a['revision'] or busy['status'] in ('pending','unknown')):return {'claimed':False,'status':busy['status'],'delivery_id':busy['id']}
        did=uid();snapshot=dict(a)
        if not a.get('watch_id'):
            prior=self.conn.execute("SELECT message_id FROM travel_deliveries WHERE comparison_id=? AND status='sent' AND watch_id IS NULL ORDER BY revision DESC LIMIT 1",(a['comparison_id'],)).fetchone()
            snapshot['previous_message_id']=prior[0] if prior else None
        self.conn.execute('INSERT INTO travel_deliveries VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',
            (did,self.owner,a.get('comparison_id'),a.get('watch_id'),a.get('watch_version'),self.chat,a['revision'],event,'pending',None,dumps(snapshot),self.ts,self.ts))
        return {'claimed':True,'delivery_id':did,'target_chat':self.chat,'previous_message_id':snapshot.get('previous_message_id'),'notification':snapshot if a.get('watch_id') else None}
    def op_check_delivery(self,a):
        d=self.conn.execute('SELECT * FROM travel_deliveries WHERE id=? AND owner=?',(a['delivery_id'],self.owner)).fetchone()
        require(d is not None and d['status']=='pending','delivery_not_pending')
        if d['watch_id']:
            w=self.watch(d['watch_id']);require(w['status']=='active' and w['version']==d['watch_version'] and instant(w['expires_at'])>self.now,'watch_send_rejected')
            saved=loads(d['snapshot_json']);current=self.op_watch_candidate(dict(saved,_delivery_id=d['id']))
            require(current.get('notify') and current['event_key']==saved['event_key'],'watch_send_rejected')
        else:
            c=self.comparison(d['comparison_id']);require(c['revision']==d['revision'],'card_version_conflict')
        return {'allowed':True}
    def op_record_delivery(self,a):
        d=self.conn.execute('SELECT * FROM travel_deliveries WHERE id=? AND owner=?',(a['delivery_id'],self.owner)).fetchone()
        require(d is not None,'delivery_unavailable');require(a['status'] in ('sent','unknown','failed'),'invalid_delivery_status')
        if d['status']=='unknown' and a['status'] in ('sent','failed'):
            evidence=a.get('reconciliation') or {}
            matched=evidence.get('delivery_id')==d['id'] and evidence.get('chat_id')==d['target_chat'] and bool(evidence.get('evidence_ref'))
            if a['status']=='sent':
                matched=matched and bool(a.get('message_id')) and evidence.get('message_id')==a['message_id']
            else:
                matched=matched and evidence.get('outcome')=='not_delivered' and not a.get('message_id')
            require(matched,'delivery_reconciliation_evidence_required')
            snapshot=loads(d['snapshot_json']);snapshot['reconciliation']=dict(evidence,observed_at=self.ts)
            self.conn.execute('UPDATE travel_deliveries SET snapshot_json=? WHERE id=?',(dumps(snapshot),d['id']))
        elif d['status']!='pending': return {'applied':False,'status':d['status']}
        if a['status']=='sent': require(bool(a.get('message_id')),'message_id_required')
        self.conn.execute('UPDATE travel_deliveries SET status=?,message_id=?,updated_at=? WHERE id=?',(a['status'],a.get('message_id'),self.ts,d['id']))
        w=self.watch(d['watch_id']) if d['watch_id'] else None
        if w is not None and a['status']=='sent' and w['version']==d['watch_version'] and w['status']=='active' and instant(w['expires_at'])>self.now:
            snapshot=loads(d['snapshot_json'])
            self.conn.execute('UPDATE travel_watches SET baseline_json=? WHERE id=?' ,(dumps({'price':snapshot['price'],'currency':snapshot['currency'],'event_key':d['event_key'],'notification_kind':snapshot.get('notification_kind','confirmed_price'),'assumptions':snapshot.get('assumptions',[]),'selected_rule_versions':snapshot.get('selected_rule_versions',[])}),d['watch_id']))
        return {'applied':True,'status':a['status']}
    def identity(self,a):
        require(a.get('sender_id')==self.owner and a.get('chat_id')==self.chat,'gateway_identity_denied')
        require(isinstance(a.get('message_id'),str) and a['message_id'],'message_id_required')
    def op_register_ingress(self,a):
        self.identity(a)
        tool=a['tool'];require(tool in ('compare_flights','verify_flight_offer','import_travel_offer','manage_flight_watch','get_flight_comparison','find_travel_promotions'),'invalid_travel_tool')
        arguments=dict(a['arguments']);arguments.pop('request_key',None)
        namespace=tool+(':'+arguments.get('operation','') if tool=='manage_flight_watch' else '')
        key=hashlib.sha256(dumps([self.owner,self.chat,a['message_id'],namespace]).encode()).hexdigest()
        old=self.conn.execute('SELECT * FROM travel_ingress WHERE id=?',(key,)).fetchone()
        # Domain refusal travels in the result: the frozen socket envelope maps
        # TravelError to BAD_REQUEST and does not preserve its domain code.
        if old and dumps(loads(old['payload_json']))!=dumps(arguments):
            return {'error':{'code':'message_operation_payload_conflict'}}
        self.validate_turn(a,tool,arguments,recheck_action=not self.consumed(tool,arguments,key))
        if not old:self.conn.execute('INSERT INTO travel_ingress VALUES (?,?,?,?,?,?)',(key,self.owner,namespace,a['message_id'],dumps(arguments),self.ts))
        return {'request_key':key}
    def consumed(self,tool,arguments,key):
        operation={'compare_flights':'compare','verify_flight_offer':'verify','import_travel_offer':'import'}.get(tool)
        if tool=='manage_flight_watch':operation='watch:'+arguments.get('operation','')
        return operation is not None and self.conn.execute('SELECT 1 FROM travel_requests WHERE owner=? AND operation=? AND request_key=?',(self.owner,operation,key)).fetchone() is not None
    def validate_turn(self,a,tool,arguments,recheck_action=True):
        turn=self.op_read_turn(a)
        require(turn is not None and not turn.get('blocked'),'trusted_turn_required')
        action=turn.get('action')
        if action and action['action']!='watch_prompt':
            require(tool==action['tool'] and dumps(arguments)==dumps(action['arguments']),'card_action_mismatch')
            # Before first execution, recheck the resolved card version and expiry.
            # Consumed exact requests replay their receipt despite later changes.
            if recheck_action:self.op_resolve_action(dict(a,action_ref=action['action_ref']))
        if tool=='import_travel_offer':
            row=self.conn.execute('SELECT * FROM travel_materials WHERE id=? AND owner=?',(arguments.get('material_ref'),self.owner)).fetchone()
            require(row is not None and row['kind']==arguments.get('material_type'),'material_unavailable')
            expected='material:'+hashlib.sha256(dumps([self.owner,a['message_id'],row['kind'],row['blob_sha']]).encode()).hexdigest()
            require(row['id']==expected and self.turn_content is not None,'material_turn_mismatch')
            content=self.turn_content
            if row['kind']=='url':
                import re
                urls=re.findall(r'https://[^\s<>]+',content)
                require(len(urls)==1,'one_material_url_required');content=urls[0]
            require(row['blob_sha']==hashlib.sha256(content.encode()).hexdigest(),'material_turn_mismatch')
    def authorize_write(self,tool,a,derived=()):
        arguments={k:v for k,v in a.items() if k not in derived}
        key=arguments.pop('request_key',None)
        namespace=tool+(':'+arguments.get('operation','') if tool=='manage_flight_watch' else '')
        row=self.conn.execute('SELECT * FROM travel_ingress WHERE id=? AND owner=? AND operation=?',(key,self.owner,namespace)).fetchone()
        require(row is not None and dumps(loads(row['payload_json']))==dumps(arguments),'trusted_ingress_required')
        # Ingress has no TTL/consumed flag: exact requests remain replayable.
        # Card-backed requests retain their existing expiry/revision checks.
        self.validate_turn({'sender_id':self.owner,'chat_id':self.chat,'message_id':row['message_id']},tool,arguments,recheck_action=not self.consumed(tool,arguments,key))
    def op_authorize_tool(self,a):
        self.authorize_write(a['tool'],a['arguments'])
        return {'authorized':True}
    def op_register_material(self,a):
        # Blob bytes were registered outside this transaction by call().
        self.identity(a);kind=a.get('kind');require(kind in ('text','url','image','forwarded_message'),'invalid_material_type')
        mid='material:'+hashlib.sha256(dumps([self.owner,a['message_id'],kind,a['_blob']['sha256']]).encode()).hexdigest()
        self.conn.execute('INSERT OR IGNORE INTO travel_materials VALUES (?,?,?,?,?)',(mid,self.owner,kind,a['_blob']['sha256'],self.ts))
        return {'material_ref':mid}
    def op_resolve_material(self,a):
        return a['_material']
    def op_import_promotion(self,a):
        self.authorize_write('import_travel_offer',a,derived=('candidate','_material'))
        old=self.cached('import',a)
        if old:return old
        material=self.op_resolve_material(a)
        if a.get('comparison_id'):self.comparison(a['comparison_id'])
        candidate=a['candidate']
        for rule in candidate.get('extracted_rules',[]):
            require(rule.get('evidence_ref')==a['material_ref'] and rule.get('eligibility_status')!='confirmed','untrusted_promotion')
            self.conn.execute('INSERT OR IGNORE INTO travel_promotions VALUES (?,?,?,?,?,?)',(self.owner,rule['rule_id'],rule['version'],a.get('comparison_id'),a['material_ref'],dumps(rule)))
        result=dict(candidate,import_id=uid(),linked_comparison_id=a.get('comparison_id'),applied=False,stored=True)
        return self.cache('import',a,result)
    def op_prepare_verify(self,a):
        self.authorize_write('verify_flight_offer',a)
        old=self.cached('verify',a)
        if old:
            done=self.cached('verify_result',a)
            return {'completed':done} if done else old
        c=self.comparison(a['comparison_id'])
        rows=self.conn.execute('SELECT * FROM travel_offers WHERE comparison_id=? AND offer_id=? ORDER BY version DESC LIMIT 1',(c['id'],a['offer_id'])).fetchone()
        require(rows is not None,'offer_unavailable');require(rows['version']==a['expected_offer_version'],'offer_version_conflict')
        active=self.conn.execute('SELECT state FROM jobs WHERE id=?',(c['job_id'],)).fetchone()
        require(active['state'] not in ('queued','leased'),'comparison_busy')
        job=self.enqueue(c['id']+':verify:'+uid(),{'comparison_id':c['id'],'owner':self.owner,'operation':'verify','arguments':{k:a[k] for k in ('comparison_id','offer_id','expected_offer_version','request_key','payment_profile_ref') if k in a}})
        self.conn.execute("UPDATE travel_comparisons SET job_id=?,status='queued',revision=revision+1 WHERE id=?",(job,c['id']))
        return self.cache('verify',a,{'comparison_id':c['id'],'offer':loads(rows['snapshot_json']),'expected_offer_version':rows['version'],'request_key':a['request_key']})
    def op_record_verification(self,a):
        c=self.fence(a)
        payload=loads(self.conn.execute('SELECT payload_json FROM jobs WHERE id=?',(c['job_id'],)).fetchone()[0])
        binding=payload.get('arguments',{})
        require(payload.get('operation')=='verify' and all(a.get(k)==v for k,v in binding.items()),'verification_binding_mismatch')
        old=self.cached('verify_result',a)
        if old:return old
        row=self.conn.execute('SELECT snapshot_json FROM travel_offers WHERE comparison_id=? AND offer_id=? AND version=?',(c['id'],a['offer_id'],a['expected_offer_version'])).fetchone()
        require(row is not None,'offer_version_conflict');old_offer=loads(row[0]);obs=a['observation'];stage=old_offer['observation_stage'];newversion=old_offer['version'];new=old_offer
        if obs.get('status')=='success':
            require(isinstance(obs.get('offer'),dict),'verification_offer_required');new=validate_offer(obs['offer'])
            require(new['observation_stage'] in ('supplier_quote','checkout'),'search_cannot_verify')
            for k in ('provider_id','segments','passengers','market','channel','currency','trip_type','cabin','fare_basis'):
                require(new.get(k)==old_offer.get(k),'verification_product_mismatch')
            for k in ('seller','fare_brand'):
                require(old_offer.get(k) in (None,'unknown','') or new.get(k)==old_offer[k],'verification_product_mismatch')
            require(all(new.get('baggage',{}).get(k)==v for k,v in old_offer.get('baggage',{}).items()),'verification_product_mismatch')
            require(instant(new['observed_at'])>=instant(old_offer['observed_at']),'older_verification')
            newversion+=1;new.update(offer_id=a['offer_id'],version=newversion);stage=new['observation_stage']
            self.conn.execute('INSERT INTO travel_offers VALUES (?,?,?,?,?)',(c['id'],a['offer_id'],newversion,dumps(new),new['observed_at']))
        difference=None
        if new.get('cash_due_now_estimate') is not None and old_offer.get('cash_due_now_estimate') is not None:difference=new['cash_due_now_estimate']-old_offer['cash_due_now_estimate']
        result={'new_offer_version':newversion,'observation_stage':stage,'checkout_observed_total':new.get('checkout_observed_total'),'eligibility':new.get('eligibility','unknown'),
                'price_change':difference,'required_user_action':obs.get('required_user_action'),'evidence_ref':new['evidence_ref'],'status':obs['status']}
        self.op_finish_job(a)
        return self.cache('verify_result',a,result)
    def op_create_actions(self,a):
        c=self.comparison(a['comparison_id']);require(a['revision']==c['revision'],'card_version_conflict')
        snapshot=self.op_read_comparison({'comparison_id':c['id']});actions={}
        for o in snapshot['offers']:
            buttons=[]
            for action in ('verify','promotions','watch_prompt'):
                aid=uid();payload={'action':action,'offer_id':o['offer_id'],'expected_offer_version':o['version']}
                self.conn.execute('INSERT INTO travel_actions VALUES (?,?,?,?,?,?,?,?)',(aid,self.owner,self.chat,c['id'],c['revision'],dumps(payload),(self.now+timedelta(minutes=10)).isoformat(),None))
                buttons.append({'action':action,'action_ref':aid})
            actions[o['offer_id']]=buttons
        return actions
    def op_resolve_action(self,a):
        self.identity(a);row=self.conn.execute('SELECT * FROM travel_actions WHERE id=? AND owner=? AND chat=?',(a.get('action_ref'),self.owner,self.chat)).fetchone()
        require(row is not None,'action_unavailable');require(instant(row['expires_at'])>self.now,'action_expired')
        c=self.comparison(row['comparison_id']);require(c['revision']==row['revision'],'card_version_conflict')
        if row['response_json']:return loads(row['response_json'])
        payload=loads(row['payload_json']);action=payload.pop('action')
        if action=='verify':tool='verify_flight_offer';args=dict(payload,comparison_id=c['id'])
        else:tool='get_flight_comparison';args={'comparison_id':c['id'],'view':'promotions' if action=='promotions' else 'summary'}
        receipt={'tool':tool,'arguments':args,'action':action,'action_ref':row['id']}
        self.conn.execute('UPDATE travel_actions SET response_json=? WHERE id=?',(dumps(receipt),row['id']))
        return receipt
    def op_pending_comparisons(self,a):
        self.invalidate_watch_jobs()
        count=a.get('max_jobs',1);integer(count,'max_jobs',1);require(count<=10,'too_many_jobs')
        rows=self.conn.execute("SELECT c.id FROM travel_comparisons c JOIN jobs j ON j.id=c.job_id WHERE c.owner=? AND j.kind='travel' AND (j.state='queued' OR (j.state='leased' AND j.lease_until<=?)) AND j.attempts<j.max_attempts ORDER BY j.id LIMIT ?",(self.owner,self.ts,count)).fetchall()
        results=[]
        for r in rows:
            c=self.op_read_comparison({'comparison_id':r[0]})
            job=self.conn.execute('SELECT j.payload_json FROM jobs j JOIN travel_comparisons c ON c.job_id=j.id WHERE c.id=?',(r[0],)).fetchone()
            payload=loads(job[0]);c['job_operation']=payload.get('operation','search');c['job_arguments']=payload.get('arguments')
            results.append(c)
        return results
    def op_public_promotion_cache(self,a):
        row=self.conn.execute("SELECT response_json FROM travel_requests WHERE owner=? AND operation='public_promotions' AND request_key=?",(self.owner,a['source_url'])).fetchone()
        data=loads(row[0]) if row else {}
        valid=data.get('status')=='success' and data.get('cache_until') and instant(data['cache_until'])>self.now
        return {'valid':bool(valid),'data':data if valid else None}
    def op_record_public_promotions(self,a):
        c=self.fence(a);data=a['public_data']
        require(data.get('source_url')=='https://www.trip.com/hot/trip.com-promo-code/','public_source_not_allowed')
        evidence='blob:'+a['_blob']['sha256']
        if data.get('status')=='success':
            require(bool(data.get('source_excerpt')) and data.get('observed_at'),'public_evidence_missing')
            for r in data.get('extracted_rules',[]):
                require(r.get('eligibility_status')!='confirmed','public_cannot_confirm_personal_eligibility')
                r=dict(r,evidence_ref=evidence,source_url=data['source_url'])
                self.conn.execute('INSERT OR IGNORE INTO travel_promotions VALUES (?,?,?,?,?,?)',(self.owner,r['rule_id'],r['version'],None,evidence,dumps(r)))
            self.conn.execute("INSERT OR REPLACE INTO travel_requests VALUES (?,'public_promotions',?,?)",(self.owner,data['source_url'],dumps(data)))
        self.conn.execute("INSERT OR REPLACE INTO travel_requests VALUES (?,'comparison_promotions',?,?)",(self.owner,c['id'],dumps(data)))
        self.conn.execute('UPDATE travel_comparisons SET revision=revision+1,updated_at=? WHERE id=?',(self.ts,c['id']))
        return {'revision':c['revision']+1,'status':data['status']}
    def op_register_turn(self,a):
        self.identity(a);material=self.op_resolve_material(a)
        expected='material:'+hashlib.sha256(dumps([self.owner,a['message_id'],material['kind'],hashlib.sha256(material['content'].encode()).hexdigest()]).encode()).hexdigest()
        require(material['material_ref']==expected,'material_turn_mismatch')
        old=self.op_read_turn(a)
        if old:
            require(old['material_ref']==a['material_ref'],'turn_payload_conflict')
            return old
        key=hashlib.sha256(dumps([self.owner,self.chat,a['message_id'],'turn']).encode()).hexdigest()
        turn={'message_id':a['message_id'],'material_ref':a['material_ref'],'action':None,'blocked':False}
        text=material['content']
        if text.startswith('/card button '):
            import json
            try:
                payload=json.loads(text[len('/card button '):])
                require(set(payload)=={'frugal_action_ref'},'invalid_frugal_action')
                turn['action']=self.op_resolve_action(dict(a,action_ref=payload['frugal_action_ref']))
            except (ValueError,TravelError,TypeError):turn['blocked']=True
        self.conn.execute('INSERT OR IGNORE INTO travel_ingress VALUES (?,?,?,?,?,?)',(key,self.owner,'turn',a['message_id'],dumps(turn),self.ts))
        return turn
    def op_read_turn(self,a):
        self.identity(a)
        row=self.conn.execute("SELECT payload_json FROM travel_ingress WHERE owner=? AND operation='turn' AND message_id=?",(self.owner,a['message_id'])).fetchone()
        return loads(row[0]) if row else None
