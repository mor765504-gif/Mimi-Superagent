# Public research MCP

`ResearchMCPServer.from_core(worker_socket, web=..., github=..., scope='secretary')`
assembles the existing public research/GitHub orchestration with `CoreClient`.
All persistence uses the research service operations; the adapter never opens SQLite.
The host supplies `WebAdapter` and `GitHubAdapter` with configured execution/HTTP
transports. Tool names and public arguments are unchanged.

For stdio, call `adapters.resources.mcp_stdio.run(handler, trusted_ingress=callback)`
from the trusted host bootstrap. The callback takes no model JSON and returns a
request key resolved from authenticated ingress. Missing ingress rejects new work;
read-only tools remain available within the host-configured Core scope. Never use
JSON-RPC IDs or model arguments as request keys. Scope is constructor configuration,
not the GitHub tool's public/owned repository selector. Core owns owner/profile mapping.
No host-only operation, host-socket fallback, database path or credential is exposed.
Core errors are reported without raw exception text; uncertain effects are not retried.

This package supplies socket and MCP composition, not live provider credentials,
gateway authentication or deployment. Run the package tests with
`PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=core:. python3 -m unittest discover -s adapters/public_research/tests -v`.
