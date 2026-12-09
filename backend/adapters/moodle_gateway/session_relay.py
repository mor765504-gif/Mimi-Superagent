"""Root-owned timer relay: container export -> gateway-owned 0600 atomic file.

Raw state never goes to stdout/stderr. Only this process reads the container
export; the gateway reads the final file as its own uid. No group/session ACLs.
"""
import argparse
import json
import os
from pathlib import Path
import stat
import tempfile
import time
from urllib.parse import urlsplit


def relay_session(source,target,*,source_uid,target_uid,target_gid,base_url,max_age_s=1200,now=time.time):
    source=Path(source);target=Path(target);fd=None;tmp=None
    try:
        for path,uid in ((source.parent,source_uid),(target.parent,target_uid)):
            info=path.lstat()
            if not stat.S_ISDIR(info.st_mode) or path.resolve()!=path or info.st_uid!=uid or info.st_mode&0o077:raise ValueError('private_parent')
        try:fd=os.open(source,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        except FileNotFoundError:
            target.unlink(missing_ok=True);return 'login_required'
        info=os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid!=source_uid or info.st_mode&0o077 or info.st_size>1024*1024:raise ValueError('private_source')
        if not 0<=now()-info.st_mtime<=max_age_s:
            target.unlink(missing_ok=True);return 'login_required'
        with os.fdopen(fd,'r',closefd=False) as f:raw=f.read(1024*1024+1)
        if len(raw.encode('utf8'))>1024*1024:raise ValueError('state_size')
        state=json.loads(raw)
        site=urlsplit(base_url);origin=site.scheme+'://'+site.netloc
        if site.scheme!='https' or site.username or site.password or site.query or site.fragment:raise ValueError('base_url')
        if set(state)!={'version','origin','userid','sesskey','cookies'} or state['version']!=1 or state['origin']!=origin or type(state['userid']) is not int or state['userid']<=0 or not isinstance(state['sesskey'],str) or not state['sesskey']:raise ValueError('state')
        cookies=state['cookies']
        if not isinstance(cookies,list) or not cookies:raise ValueError('cookies')
        for c in cookies:
            if set(c)!={'name','value','domain','path','secure','httpOnly','expires','hostOnly'} or c['name']!='MoodleSession' or not isinstance(c['value'],str) or not c['value'] or c['domain'].lstrip('.')!=site.hostname or c['path']!='/' or any(type(c[k]) is not bool for k in ('secure','httpOnly','hostOnly')) or not c['secure'] or type(c['expires']) not in (int,float):raise ValueError('cookie_scope')
        if not any(c['expires']==-1 or c['expires']>now() for c in cookies):
            target.unlink(missing_ok=True);return 'login_required'
        out,tmp=tempfile.mkstemp(prefix='.session-',dir=target.parent)
        with os.fdopen(out,'w') as f:
            os.fchown(f.fileno(),target_uid,target_gid);os.fchmod(f.fileno(),0o600)
            json.dump(state,f,separators=(',',':'));f.flush();os.fsync(f.fileno())
        os.utime(tmp,(info.st_mtime,info.st_mtime));os.replace(tmp,target);tmp=None
        parent=os.open(target.parent,os.O_RDONLY|os.O_DIRECTORY)
        try:os.fsync(parent)
        finally:os.close(parent)
        return 'ok'
    except Exception:return 'unavailable'
    finally:
        if fd is not None:os.close(fd)
        if tmp is not None:os.unlink(tmp)


def main():
    parser=argparse.ArgumentParser()
    for arg in ('source','target','base-url'):parser.add_argument('--'+arg,required=True)
    for arg in ('source-uid','target-uid','target-gid'):parser.add_argument('--'+arg,type=int,required=True)
    args=vars(parser.parse_args());status=relay_session(args.pop('source'),args.pop('target'),**args)
    # Expiry is expected: Core reports needs_authorization and the existing
    # collector login monitor asks for noVNC login. Never launch a browser.
    return int(status=='unavailable')

if __name__=='__main__':raise SystemExit(main())
