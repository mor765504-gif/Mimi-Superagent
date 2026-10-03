"""Existing Core MCP proxy with enough time for a bounded gateway read.

No gateway service or auth loader runs in Hermes. Profile tools.include limits
this entry to Moodle's five tools; I0 still owns Core's reviewed allowlist/specs.
"""
import os
from assisthub_core.tools.mcp_server import CoreDispatcher, serve


def main():
    serve(CoreDispatcher(os.environ['ASSISTHUB_CORE_SOCKET'],timeout=125))


if __name__=='__main__':main()
