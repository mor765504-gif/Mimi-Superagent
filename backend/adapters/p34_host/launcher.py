"""Default-only isolated P34 launcher, without modifying the P2 launch CLI."""
import argparse
import os
from pathlib import Path
import sys
from adapters.intelligence.stdio_env import load_luna_env

SERVERS={'public-research':'adapters.public_research.mcp_server','ebook-acquire':'adapters.ebook_acquire.mcp_server'}


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--env-file',required=True); parser.add_argument('--server',required=True,choices=tuple(SERVERS))
    parser.add_argument('--bootstrap',required=True); parser.add_argument('--socket',required=True)
    parser.add_argument('--scope',required=True,choices=('default',)); parser.add_argument('--host-path')
    args=parser.parse_args(argv)
    try:
        env=load_luna_env(args.env_file)
        root=Path(__file__).resolve().parents[2]
        paths=[str(root/'core'),str(root)]
        if args.host_path:paths.append(str(Path(args.host_path).resolve()))
        for name in ('ASSISTHUB_NOTIFY_BACKEND','ASSISTHUB_WECOM_OUTBOX','ASSISTHUB_WECOM_OWNER_USERID','ASSISTHUB_WECOM_CHAT_ID'):
            if name in os.environ:env[name]=os.environ[name]
        env.update(PATH=os.defpath,PYTHONPATH=os.pathsep.join(paths),PYTHONDONTWRITEBYTECODE='1',PYTHONUNBUFFERED='1')
        os.execve(sys.executable,[sys.executable,'-m',SERVERS[args.server],'--bootstrap',args.bootstrap,'--socket',args.socket,'--scope',args.scope],env)
        return 0
    except (RuntimeError,OSError):
        print('p34host startup: isolated launcher unavailable',file=sys.stderr); return 2


if __name__=='__main__':raise SystemExit(main())
