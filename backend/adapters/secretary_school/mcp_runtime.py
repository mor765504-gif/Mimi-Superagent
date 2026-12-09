"""Explicit authenticated stdio entrypoint; no Core socket access or provider key."""
import asyncio
import os
import sys
from .broker import BrokerClient
from .mcp_server import serve
from .runtime import AuthenticatedBridge
from .turn_auth import TurnVerifier, load_key


def main():
    try:
        verifier=TurnVerifier(load_key(os.environ['SCHOOL_TURN_KEY_FILE']),
                              owner=os.environ['SCHOOL_OWNER_ID'],chat=os.environ['SCHOOL_CHAT_ID'])
        bridge=AuthenticatedBridge(verifier,BrokerClient(os.environ['SCHOOL_BROKER_SOCKET']))
    except (KeyError,ValueError,OSError):
        sys.stderr.write('school authenticated runtime configuration missing.\n');return 78
    asyncio.run(serve(bridge,sys.stdin,sys.stdout));return 0

if __name__=='__main__': raise SystemExit(main())
