"""Explicit isolated browser host consumer; synthetic identity, actual selected runtime.

No side effects on import or --help. The backend must be a separately frozen,
accepted source root; this harness never patches or downloads it.
"""
import argparse, asyncio, ctypes, hashlib, importlib.util, json, os, re, subprocess, sys, threading, time
from pathlib import Path


def existing_dir(value, label):
    p=Path(value)
    if not p.is_absolute() or not p.is_dir(): raise ValueError(label+' must be an existing absolute directory')
    return p.resolve()

def new_output(value):
    p=Path(value)
    if not p.is_absolute(): raise ValueError('output must be absolute')
    p.mkdir(mode=0o700)
    return p.resolve()

def process_identity(pid):
    if type(pid) is not int or pid < 1: return None
    result=subprocess.run(['ps','-p',str(pid),'-o','pid=,ppid=,lstart='],capture_output=True,text=True)
    if result.returncode: return None
    fields=result.stdout.strip().split(None,2)
    if len(fields)!=3 or not fields[0].isdigit() or not fields[1].isdigit() or not fields[2].strip():return None
    return int(fields[0]),int(fields[1]),fields[2].strip()

def process_tree():
    # Global observation deliberately contains numeric IDs only, never argv.
    rows=subprocess.check_output(['ps','-axo','pid=,ppid='],text=True)
    tree={}
    for line in rows.splitlines():
        parts=line.split()
        if len(parts)!=2 or not all(p.isdigit() for p in parts):raise RuntimeError('invalid process tree output')
        pid,parent=map(int,parts)
        if pid in tree:raise RuntimeError('ambiguous process tree')
        tree[pid]=parent
    return tree

def process_executable(pid):
    if sys.platform=='darwin':
        lib=ctypes.CDLL('/usr/lib/libproc.dylib',use_errno=True)
        lib.proc_pidpath.argtypes=(ctypes.c_int,ctypes.c_void_p,ctypes.c_uint32)
        lib.proc_pidpath.restype=ctypes.c_int
        buf=ctypes.create_string_buffer(4096)
        if lib.proc_pidpath(pid,buf,len(buf))<=0:return None
        return os.fsdecode(buf.value)
    if sys.platform.startswith('linux'):
        try:return os.readlink(f'/proc/{pid}/exe')
        except OSError:return None
    return None

def process_command(pid):
    result=subprocess.run(['ps','-p',str(pid),'-o','command='],capture_output=True,text=True)
    return result.stdout.strip() if result.returncode==0 else None

def find_owned_browser(driver,driver_identity,directory,executable,tree,identity,command,exe):
    if (type(driver) is not int or driver<1 or not driver_identity or driver_identity[0]!=driver or
        identity(driver)!=driver_identity or driver not in tree or tree[driver]!=driver_identity[1]):
        raise RuntimeError('owned driver identity unavailable or changed')
    if not os.path.isabs(directory) or not os.path.isabs(executable):raise ValueError('owned paths must be absolute')
    def chain(pid):
        seen=set(); result=[]
        while pid!=driver:
            if pid in seen or pid not in tree or tree[pid]<=0:return None
            seen.add(pid);result.append(pid);pid=tree[pid]
        return result
    def snapshot(path):
        if identity(driver)!=driver_identity:return None
        values=[]
        for pid in path:
            value=identity(pid)
            if not value or value[0]!=pid or value[1]!=tree[pid] or not value[2]:return None
            values.append(value)
        return values
    matches=[]
    for pid in sorted(tree):
        path=chain(pid)
        if not path:continue
        before=snapshot(path)
        if before is None:continue
        binary=exe(pid)
        if not binary or os.path.realpath(binary)!=os.path.realpath(executable):continue
        if snapshot(path)!=before:continue
        argv=command(pid)  # Only the twice-confirmed owned descendant is inspected.
        if snapshot(path)!=before or not argv:continue
        if not re.search(r'(?:^|\s)--user-data-dir='+re.escape(directory)+r'(?=\s|$)',argv):continue
        if re.search(r'(?:^|\s)--type=',argv):continue
        matches.append((pid,before[0][2]))
    if identity(driver)!=driver_identity or len(matches)!=1:raise RuntimeError('owned target browser PID is not uniquely identified')
    return matches[0]

class OwnedObservationError(RuntimeError):
    def __init__(self,message,diagnostics):
        super().__init__(message);self.diagnostics=list(diagnostics)

def observe_owned_browser(driver,driver_identity,directory,executable,read_tree,identity,command,exe,alive,*,attempts=8,interval=.15,sleep=time.sleep):
    """Accept only two consecutive identical owned paths; never enumerate argv globally."""
    if type(attempts) is not int or not 2<=attempts<=20 or type(interval) not in (int,float) or not 0<=interval<=1:raise ValueError('invalid observation bounds')
    if type(driver) is not int or driver<1 or not driver_identity or driver_identity[0]!=driver or not os.path.isabs(directory) or not os.path.isabs(executable):raise ValueError('invalid owned observation inputs')
    diagnostics=[];seen={};prior=None
    def get_identity(pid):
        try:return identity(pid)
        except OSError:return None
    def driver_ok():return alive() is True and get_identity(driver)==driver_identity
    def abort(message,entry=None):
        if entry is not None:diagnostics.append(entry)
        raise OwnedObservationError(message,diagnostics)
    for iteration in range(attempts):
        counts={k:0 for k in ('descendants','identity_unavailable','exe_unavailable','wrong_exe','argv_unavailable','profile_mismatch','helper_type','matches')}
        entry={'iteration':iteration+1,'driver_verified':False,'tree':'unknown','counts':counts,'owned':[]}
        if not driver_ok():abort('owned driver identity changed',entry)
        entry['driver_verified']=True
        try:tree=read_tree()
        except (OSError,subprocess.SubprocessError):
            entry['tree']='unavailable';diagnostics.append(entry);prior=None
            if not driver_ok():abort('owned driver identity changed')
            if iteration+1<attempts:sleep(interval)
            continue
        except RuntimeError:abort('invalid numeric process tree',entry)
        if type(tree) is not dict or any(type(k) is not int or type(v) is not int for k,v in tree.items()):abort('invalid numeric process tree',entry)
        if not driver_ok():abort('owned driver identity changed',entry)
        if driver not in tree:
            entry['tree']='driver_missing';diagnostics.append(entry);prior=None
            if iteration+1<attempts:sleep(interval)
            continue
        if tree[driver]!=driver_identity[1]:abort('owned driver parent changed',entry)
        entry['tree']='available'
        def chain(pid):
            visited=set();path=[]
            while pid!=driver:
                if pid in visited or pid not in tree or tree[pid]<=0:return None
                visited.add(pid);path.append(pid);pid=tree[pid]
            return path
        def snapshot(path):
            if not driver_ok():abort('owned driver identity changed',entry)
            result=[]
            for pid in path:
                value=get_identity(pid)
                if value is None:return None
                if type(value) is not tuple or len(value)!=3 or value[0]!=pid or value[1]!=tree[pid] or not value[2]:abort('owned descendant identity changed',entry)
                if pid in seen and seen[pid]!=value:abort('owned descendant PID reused',entry)
                seen[pid]=value;result.append(value)
            return tuple(result)
        matches=[]
        for pid in sorted(tree):
            path=chain(pid)
            if not path:continue
            counts['descendants']+=1
            before=snapshot(path)
            if before is None:counts['identity_unavailable']+=1;entry['owned'].append({'pid':pid,'result':'identity_unavailable'});continue
            try:binary=exe(pid)
            except OSError:binary=None
            if not binary:counts['exe_unavailable']+=1;entry['owned'].append({'pid':pid,'result':'exe_unavailable'});continue
            if os.path.realpath(binary)!=os.path.realpath(executable):counts['wrong_exe']+=1;entry['owned'].append({'pid':pid,'result':'wrong_exe'});continue
            check=snapshot(path)
            if check is None:counts['identity_unavailable']+=1;entry['owned'].append({'pid':pid,'result':'identity_unavailable'});continue
            if check!=before:abort('owned descendant PID reused',entry)
            try:argv=command(pid)  # Only a confirmed owned descendant with the exact executable.
            except OSError:argv=None
            check=snapshot(path)
            if check is None:counts['identity_unavailable']+=1;entry['owned'].append({'pid':pid,'result':'identity_unavailable'});continue
            if check!=before:abort('owned descendant PID reused',entry)
            if not argv:counts['argv_unavailable']+=1;entry['owned'].append({'pid':pid,'result':'argv_unavailable'});continue
            if not re.search(r'(?:^|\s)--user-data-dir='+re.escape(directory)+r'(?=\s|$)',argv):counts['profile_mismatch']+=1;entry['owned'].append({'pid':pid,'result':'profile_mismatch'});continue
            if re.search(r'(?:^|\s)--type=',argv):counts['helper_type']+=1;entry['owned'].append({'pid':pid,'result':'helper_type'});continue
            matches.append((pid,before));counts['matches']+=1;entry['owned'].append({'pid':pid,'result':'match'})
        if not driver_ok():abort('owned driver identity changed',entry)
        diagnostics.append(entry)
        if len(matches)>1:abort('ambiguous owned target browser')
        # An unreadable owned descendant could hide a second matching browser.
        incomplete=any(counts[k] for k in ('identity_unavailable','exe_unavailable','argv_unavailable'))
        entry['readiness']='metadata_incomplete' if incomplete else 'complete'
        current=matches[0] if matches and not incomplete else None
        if current and prior and current!=prior:abort('owned target identity changed')
        if current and current==prior:return (current[0],current[1][0][2]),diagnostics
        prior=current
        if iteration+1<attempts:sleep(interval)
    abort('owned target browser PID is not uniquely and stably identified')

def typed_state(value):
    return (type(value) is dict and set(value)=={'version','handle','generation','control','status','viewport'} and value['version']=='browser-ui/1' and type(value['handle']) is str and bool(value['handle']) and type(value['generation']) is int and value['generation']>0 and value['control'] in ('agent','self','other') and value['status'] in ('confirmed','unknown','closed') and type(value['viewport']) is dict and set(value['viewport'])=={'width','height'} and type(value['viewport']['width']) is int and type(value['viewport']['height']) is int and 0<value['viewport']['width']<=2048 and 0<value['viewport']['height']<=1536)

def validate_evidence(value):
    if type(value) is not dict or value.get('status')!='SCOPED_CONTROLLED_PASS' or value.get('syntheticIdentity') is not True or value.get('humanVisualApproval') is not False: raise ValueError('invalid evidence scope')
    if value.get('agentDenied')!='BROWSER_DENIED' or value.get('staleDisconnect')!=409 or value.get('expired')!=410 or value.get('anonymous')!=401 or value.get('wrongProfile')!=401 or value.get('wrongPrincipal')!=403: raise ValueError('missing negative evidence')
    discovery=value.get('discovery') or {};preview=value.get('preview') or {}
    server,client=discovery.get('server'),discovery.get('client')
    if type(server) is not list or type(client) is not list or len(server)!=30 or len(client)!=28 or len(set(server))!=30 or len(set(client))!=28 or 'browser_runtime' not in server or 'browser_runtime' not in client or discovery.get('failed')!=[] or discovery.get('generic')!=0: raise ValueError('normal discovery not established')
    if (preview.get('width'),preview.get('height'),preview.get('capturesAtOpen'))!=(800,600,1) or len(preview.get('digest',''))!=64 or value.get('physicalInput') is not True or value.get('noCapturesAfterClose') is not True: raise ValueError('missing consumer evidence')
    viewport=value.get('uiViewport')
    if type(viewport) is not dict or set(viewport)!={'width','height','deviceScaleFactor'} or any(type(viewport[k]) is not int for k in viewport) or viewport!={'width':1280,'height':900,'deviceScaleFactor':1}:raise ValueError('desktop viewport not verified')

def validate_ui_evidence(live, final, pid, closed, profile_path, executable):
    def identity(value):
        if type(value) is not dict or set(value)!={'pid','start_id','profile_path','executable'} or type(value['pid']) is not int or not 0<value['pid']<=9007199254740991:return False
        for key in ('profile_path','executable'):
            path=value[key]
            if type(path) is not str or not os.path.isabs(path) or '\0' in path or os.path.realpath(path)!=path:return False
        start=value['start_id']
        if type(start) is not dict or set(start)!={'kind','value'}:return False
        if start['kind']=='linux-proc-start-ticks':return type(start['value']) is int and 0<=start['value']<=9007199254740991
        if start['kind']=='darwin-ps-lstart':return type(start['value']) is str and bool(start['value'].strip()) and start['value']==start['value'].strip() and '\0' not in start['value']
        return False
    if not identity(live) or not identity(final) or live!=final or type(pid) is not int or pid!=live['pid'] or live['profile_path']!=os.path.realpath(profile_path) or live['executable']!=os.path.realpath(executable):raise ValueError('UI Chrome live identity mismatch')
    if (type(closed) is not dict or set(closed)!={'identity','closeSent','exitObserved','closeObserved','exitCode','signal','normal'} or not identity(closed['identity']) or closed['identity']!=live or any(closed[k] is not True for k in ('closeSent','exitObserved','closeObserved','normal')) or type(closed['exitCode']) is not int or closed['exitCode']!=0 or closed['signal'] is not None):raise ValueError('UI Chrome close unconfirmed')

def write_retained(dest,reason,owner,client,driver,target,ui_live,observe=process_identity):
    """Private exact-PID diagnostics only; never infer successful cleanup."""
    def observed(pid):
        try:return observe(pid)
        except Exception:return None
    def item(expected):
        if not expected:return {'pid':None,'expected_start':None,'observed_start':None,'state':'unknown'}
        pid,_,start=expected
        current=observed(pid)
        return {'pid':pid,'expected_start':start,'observed_start':current[2] if current else None,
                'state':'unknown_start' if start is None else ('observed_same_start' if current and current[2]==start else ('absent_or_unobservable' if current is None else 'identity_changed'))}
    record={'status':'UNRESOLVED_RETAINED','reason':reason,'owner':item(owner),'client':item(client),'driver':item(driver),'target':item(target)}
    if type(ui_live) is dict and type(ui_live.get('pid')) is int and ui_live['pid']>0:
        current=observed(ui_live['pid'])
        record['ui_chrome']={'pid':ui_live['pid'],'start_id':ui_live.get('start_id'),'observed_start':current[2] if current else None,
                             'state':'observed_unverified' if current else 'absent_or_unobservable'}
    else:record['ui_chrome']={'pid':None,'start_id':None,'observed_start':None,'state':'unknown'}
    with open(dest/'retained.json','x',encoding='utf-8') as output:
        os.fchmod(output.fileno(),0o600);json.dump(record,output,indent=2);output.flush();os.fsync(output.fileno())
    return record

def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    for flag in ('ui-root','backend-root','profile-root','output','target-chrome','ui-chrome'):parser.add_argument('--'+flag,required=True)
    args=parser.parse_args(argv)
    ui=existing_dir(args.ui_root,'UI root');backend=existing_dir(args.backend_root,'backend root');profiles=existing_dir(args.profile_root,'profile producer root')
    target=Path(args.target_chrome);chrome=Path(args.ui_chrome)
    if not target.is_absolute() or not target.is_file() or not chrome.is_absolute() or not chrome.is_file():raise ValueError('explicit browser executables must be absolute existing files')
    if importlib.util.find_spec('playwright') is None:raise RuntimeError('NOT_RUN: selected Python has no playwright; install/substitution not performed')
    # Refuse an existing output before any Core or browser is started.
    dest=new_output(args.output);print('ACTUAL_EVIDENCE_DIR',dest,flush=True)
    for p in (ui,backend,backend/'core'):sys.path.insert(0,str(p))
    from assisthub_core.store import Store
    from assisthub_core.service_host import CoreServiceHost
    from assisthub_core.groups import GroupsService
    from assisthub_core import enterprise_contracts as cb
    from adapters.browser_runtime.engine import BrowserEngine, BoundBrowserSession
    from adapters.browser_runtime.takeover import AtomicSessionAuthority
    from adapters.browser_runtime.host import BrowserHostService
    profile_path=profiles/'adapters/browser_runtime/profiles.py'
    if not profile_path.is_file():raise ValueError('profile producer path missing')
    profile_spec=importlib.util.spec_from_file_location('d03_browser201_profiles',profile_path)
    profile_module=importlib.util.module_from_spec(profile_spec);sys.modules[profile_spec.name]=profile_module;profile_spec.loader.exec_module(profile_module)
    AsyncProfileManager=profile_module.AsyncProfileManager
    from server.shared.ui26_host import create_application
    from server.app import create_server
    from server.shared.transport import ApiError
    import adapters.browser_runtime.host as host_module
    import adapters.browser_runtime.engine as engine_module
    import adapters.browser_runtime.takeover as takeover_module
    if not Path(profile_module.__file__).resolve().is_relative_to(profiles):raise RuntimeError('profile producer is not from explicit root')
    loop=asyncio.new_event_loop();ready=threading.Event()
    def run_loop():asyncio.set_event_loop(loop);ready.set();loop.run_forever()
    worker=threading.Thread(target=run_loop,name='browser-owner');worker.start();ready.wait(5)
    def owned(coro):return asyncio.run_coroutine_threadsafe(coro,loop).result(45)
    store=host=http=None;thread=None;lease=None;service=None;success=False;registered=False;uncertain=False
    owner_identity=process_identity(os.getpid()) or (os.getpid(),0,None)
    client_identity=driver_identity=target_identity=None
    def retain(reason):
        live=None;path=dest/'ui-chrome-live.json'
        try:
            if path.is_file() and path.stat().st_size<=4096:live=json.loads(path.read_text())
        except (OSError,ValueError):pass
        try:write_retained(dest,reason,owner_identity,client_identity,driver_identity,target_identity,live)
        except Exception as error:print('RETAINED_DIAGNOSTIC_FAILED',type(error).__name__,flush=True)
    try:
        store=Store(dest/'core.db',dest/'blobs');host=CoreServiceHost(store,scopes={},memory_bindings={},mail_bindings={})
        group_service=GroupsService(store)
        group_identity=dict(authenticated=True,principal='fixture-owner',profile='fixture-profile',allowed_sessions=[],allowed_seats=[])
        reserved=group_service.call('reserve',dict(kind='side',name='Synthetic browser fixture',members=[],request_key='fixture-seed'),group_identity)
        admitted=group_service.call('activate',dict(resource_id=reserved['resource_id']),group_identity)
        fixture_session=admitted['session_id']
        ref=dict(customer_domain='opaque:'+'1'*32,identity='opaque:'+'2'*32,profile_ref='opaque:'+'3'*32,runtime_instance='opaque:'+'4'*32,generation=1,control_owner='opaque:'+'2'*32)
        engine=BrowserEngine(None);authority=AtomicSessionAuthority(ref,engine,cb.validate_cb_operational_request,cb.validate_cb_result,cb.CB_VERSION)
        captures=[];launch_info={};real_screenshot=engine.screenshot
        async def measured_screenshot():
            data=await real_screenshot();captures.append(hashlib.sha256(data).hexdigest());return data
        engine.screenshot=measured_screenshot
        class SyntheticCredentials:
            def resolve(self,reference,identity):
                if (reference,identity)!=('synthetic-only',ref['identity']):raise ValueError('synthetic scope mismatch')
                return object()
        async def launch(directory,handle,instance):
            from playwright.async_api import async_playwright
            if instance!=ref['runtime_instance']:raise ValueError('wrong instance')
            manager=async_playwright();pw=await manager.start()
            try:
                driver=manager._connection._transport._proc
                driver_pid=driver.pid
                driver_identity=process_identity(driver_pid)
                if driver.returncode is not None or not driver_identity or driver_identity[:2]!=(driver_pid,os.getpid()):raise RuntimeError('owned Playwright driver unavailable')
                context=await pw.chromium.launch_persistent_context(str(directory),headless=True,chromium_sandbox=True,executable_path=str(target),args=['--host-resolver-rules=MAP * ~NOTFOUND'],viewport={'width':800,'height':600})
                engine._context=context;engine._page=context.pages[0] if context.pages else await context.new_page();engine._playwright=pw
                launch_info.update(directory=str(directory),driver=driver,driver_identity=driver_identity)
                return engine
            except BaseException:
                await pw.stop();raise
        async def reject_recovery(_):raise RuntimeError('unexpected previous profile state')
        manager=AsyncProfileManager(dest/'profiles',SyntheticCredentials(),launch,reject_recovery,BoundBrowserSession,authority,cb.validate_cb_operational_request,cb.validate_cb_result)
        lease=owned(manager.open(ref,ref['identity'],'synthetic-only'))
        driver=launch_info['driver'];driver_identity=launch_info['driver_identity']
        if driver.returncode is not None:raise RuntimeError('owned Playwright driver exited')
        try:
            (target_pid,target_start),observation=observe_owned_browser(driver.pid,driver_identity,launch_info['directory'],str(target),process_tree,process_identity,process_command,process_executable,lambda:driver.returncode is None)
        except OwnedObservationError as error:
            path=dest/'owned-target-observation.json'
            with open(path,'x',encoding='utf-8') as output:
                os.fchmod(output.fileno(),0o600);json.dump({'status':'FAIL','reason':str(error),'samples':error.diagnostics},output,indent=2)
            print('OWNED_TARGET_OBSERVATION_FAIL',str(error),flush=True)
            raise
        with open(dest/'owned-target-observation.json','x',encoding='utf-8') as output:
            os.fchmod(output.fileno(),0o600);json.dump({'status':'STABLE','samples':observation},output,indent=2)
        if driver.returncode is not None or process_identity(driver.pid)!=driver_identity:raise RuntimeError('owned Playwright driver changed')
        target_identity=process_identity(target_pid)
        if not target_identity or target_identity[2]!=target_start:raise RuntimeError('owned target identity changed')
        def allowed(*,principal,profile,session_id):
            if (principal,profile,session_id)!=('fixture-owner','fixture-profile',fixture_session):return False
            try:return group_service.call('session_access',{'session_id':session_id},group_identity)=={'session_id':session_id}
            except Exception:return False
        service=BrowserHostService(loop,allowed)
        async def close_callback():
            current=await authority.query()
            result=await lease.close(ref['identity'],current['session'])
            if result.get('outcome')!='success':raise RuntimeError('profile close unresolved')
        owned(service.register(principal='fixture-owner',profile='fixture-profile',session_id=fixture_session,reference=ref,bound=lease._bound,authority=authority,viewport={'width':800,'height':600},close_callback=close_callback))
        registered=True
        async def agent(op,payload):
            current=await authority.query()
            return await service.agent_call(principal='fixture-owner',profile='fixture-profile',session_id=fixture_session,reference=current['session'],operation=op,payload=payload)
        from urllib.parse import quote
        html='<button id="b" onclick="this.textContent=\'clicked\'">target</button><input id="i"><p>synthetic fixture</p>'
        owned(agent('navigate',{'url':'data:text/html,'+quote(html)}))
        class Access:
            def read_context(self,auth):
                if auth.get('principal')!='fixture-owner':raise PermissionError()
                return dict(version='enterprise-context/1',session_id=fixture_session,customer_id='synthetic-customer',principal_id='fixture-owner',generation=1,capabilities=dict(finance='unconfigured',meetings='unconfigured',browser='available'))
        verified=threading.local()
        def verify(request):
            cookie=request.headers.get('Cookie','')
            verified.wrong_profile='d03-fixture=profile-other' in cookie
            if verified.wrong_profile:return 'fixture-selector'
            if 'd03-fixture=owner' in cookie:return 'fixture-selector'
            if 'd03-fixture=other' in cookie:return 'other-selector'
            return None
        def identity(selector):
            if selector=='fixture-selector':return dict(authenticated=True,principal='fixture-owner',profile='wrong-profile' if getattr(verified,'wrong_profile',False) else 'fixture-profile',allowed_sessions=[])
            if selector=='other-selector':return dict(authenticated=True,principal='fixture-other',profile='fixture-profile',allowed_sessions=[])
            return None
        app=create_application(host,root=ui,identity_for=identity,verify_session=verify,native_for=lambda _:None,selectors={('fixture-owner','fixture-profile'):'fixture-selector',('fixture-other','fixture-profile'):'other-selector'},services={'browser_runtime':service,'enterprise_access':Access()})
        @app.route('POST','/api/features/browser_fixture/control')
        def control(request):
            if request.auth.get('principal')!='fixture-owner':raise ApiError(403,'FIXTURE_DENIED','Fixture denied')
            body=request.json
            if type(body) is not dict or set(body)!={'operation'} or body['operation'] not in ('inspect','agent-key'):
                raise ApiError(400,'FIXTURE_BAD_REQUEST','Invalid fixture request')
            if body['operation']=='agent-key':
                try:owned(agent('key',{'key':'X'}));return {'outcome':'success'}
                except Exception as exc:return {'outcome':'denied','code':getattr(exc,'code','ERROR')}
            async def inspect_page():
                return {'button':await engine._page.locator('#b').inner_text(),'input':await engine._page.locator('#i').input_value(),'button_rect':await engine._page.locator('#b').bounding_box(),'input_rect':await engine._page.locator('#i').bounding_box(),'ref':(await authority.query())['session']['generation'],'captures':len(captures),'last_digest':captures[-1] if captures else None}
            return owned(inspect_page())
        http=create_server(app,0);thread=threading.Thread(target=http.serve_forever);thread.start()
        async def target_metadata():
            cdp=await engine._context.new_cdp_session(engine._page)
            try:return {'target':(await cdp.send('Target.getTargetInfo'))['targetInfo']['targetId'],'browser_version':(await cdp.send('Browser.getVersion'))['product']}
            finally:await cdp.detach()
        metadata=owned(target_metadata())
        modules=[host_module,engine_module,takeover_module,profile_module]
        ui_files=['server/shared/ui26_host.py','server/features/browser_runtime/feature.py','web/shell/enterprise.js','web/shared/browser_runtime/preview.js','web/shared/browser_runtime/port.js']
        identity_record={'ui_pid':os.getpid(),'driver_pid':driver.pid,'driver_start':driver_identity[2],'target_pid':target_pid,'target_start':target_start,'target':metadata,'owner_thread':worker.ident,'port':http.server_port,'python':sys.version,'origins':{m.__name__:str(Path(m.__file__).resolve()) for m in modules},'hashes':{m.__name__:hashlib.sha256(Path(m.__file__).read_bytes()).hexdigest() for m in modules},'ui_hashes':{p:hashlib.sha256((ui/p).read_bytes()).hexdigest() for p in ui_files},'synthetic_identity':True,'engine_instance':'one registered BrowserEngine','profile_manager':'AsyncProfileManager','viewport':{'width':800,'height':600}}
        (dest/'identity.json').write_text(json.dumps(identity_record,indent=2))
        cmd=['node',str(Path(__file__).with_name('d03_browser_host_browser.mjs')),str(http.server_port),str(dest),str(chrome)]
        child=subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,env=dict(os.environ))
        client_identity=process_identity(child.pid) or (child.pid,0,None)
        try:stdout,stderr=child.communicate(timeout=150)
        except subprocess.TimeoutExpired:
            child.terminate()
            try:stdout,stderr=child.communicate(timeout=15)
            except subprocess.TimeoutExpired:
                uncertain=True;retain('client did not stop; resources retained');raise RuntimeError('client teardown unresolved')
        (dest/'client.stdout').write_text(stdout);(dest/'client.stderr').write_text(stderr)
        if child.returncode:raise RuntimeError('browser consumer exit '+str(child.returncode))
        evidence=json.loads((dest/'browser-result.json').read_text());validate_evidence(evidence)
        validate_ui_evidence(json.loads((dest/'ui-chrome-live.json').read_text()),evidence.get('uiChromeIdentity'),evidence.get('uiChromePid'),json.loads((dest/'ui-chrome-close.json').read_text()),str(dest/'ui-profile'),str(chrome.resolve()))
        success=True
    finally:
        if uncertain:
            print('UNRESOLVED: owned client and authority retained; no forced cleanup',flush=True)
            raise RuntimeError('unresolved owned client; owner loop retained')
        if http is not None:http.shutdown();http.server_close()
        if thread is not None:thread.join(10)
        if service is not None:
            try:owned(service.shutdown())
            except Exception as error:
                success=False;uncertain=True;(dest/'close-error.txt').write_text(type(error).__name__+': '+str(error));print('CLOSE_UNKNOWN retained',flush=True)
        if lease is not None and not registered:
            async def close_unregistered():
                current=await authority.query()
                result=await lease.close(ref['identity'],current['session'])
                if result.get('outcome')!='success':raise RuntimeError('unregistered profile close unresolved')
            try:owned(close_unregistered())
            except Exception as error:
                success=False;uncertain=True;(dest/'close-error.txt').write_text(type(error).__name__+': '+str(error));print('CLOSE_UNKNOWN retained',flush=True)
        if uncertain:
            retain('profile close unresolved; owner loop and locks retained');raise RuntimeError('profile close unresolved; owner loop retained')
        if success and 'target_pid' in locals():
            for _ in range(50):
                check=subprocess.run(['ps','-p',str(target_pid),'-o','lstart='],capture_output=True,text=True)
                if check.returncode or check.stdout.strip()!=target_start:break
                time.sleep(.1)
            else:success=False;print('OWNED_TARGET_STILL_ALIVE',flush=True)
        if host is not None:host.material_authority.close()
        if store is not None:store.close()
        loop.call_soon_threadsafe(loop.stop);worker.join(10)
        if worker.is_alive():success=False;print('OWNER_LOOP_NOT_CLOSED',flush=True)
        else:loop.close()
    if not success:raise RuntimeError('consumer or close outcome unresolved')
    print('BROWSER_HOST_SCOPED_PASS',flush=True)
if __name__=='__main__':main()
