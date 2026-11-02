"""MCP handler with a worker-socket factory and trusted host ingress context."""
import json
from assisthub_core.core_protocol import CoreError, CoreUnavailable


def schema(properties, required=()):
    return {"type": "object", "properties": properties, "required": list(required), "additionalProperties": False}


STRING = {"type": "string", "minLength": 1}
TOOLS = [
    {"name": "research_public", "description": "Public research with source links and coverage gaps.",
     "inputSchema": schema({"question": STRING, "mode": {"enum": ["lookup", "research"]},
                            "language_policy": STRING, "allowed_domains": {"type": "array", "items": STRING}}, ["question"])},
    {"name": "inspect_github", "description": "Read repository metadata or an exact file/ref; owned repositories require host allowlist.",
     "inputSchema": schema({"query": STRING, "repo": STRING, "ref": STRING, "path": STRING,
                            "scope": {"enum": ["public", "owned"]}, "page": {"type": "integer", "minimum": 1, "maximum": 50},
                            "per_page": {"type": "integer", "minimum": 1, "maximum": 100}})},
    {"name": "get_research_result", "description": "Read the saved result without new provider usage.",
     "inputSchema": schema({"execution_id": STRING}, ["execution_id"])},
]


class ResearchMCPServer:
    def __init__(self, service):
        self.service = service

    @classmethod
    def from_core(cls, socket_path, *, web, github, scope='secretary'):
        from .core_port import CoreResearchPort
        from .service import PublicResearchService
        return cls(PublicResearchService(CoreResearchPort(socket_path, scope=scope), web, github))

    async def handle(self, message, *, request_key=None):
        mid = message.get("id")
        if "id" not in message:
            return None
        try:
            method = message["method"]
            if method == "initialize":
                result = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}},
                          "serverInfo": {"name": "assisthub-public-research", "version": "0.1.0"}}
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                params = message["params"]
                name, args = params["name"], params.get("arguments", {})
                if name == "get_research_result":
                    if set(args) != {"execution_id"} or not isinstance(args["execution_id"], str):
                        raise ValueError("invalid_result_lookup")
                    data = self.service.get_research_result(args["execution_id"])
                elif name in ("research_public", "inspect_github"):
                    if not isinstance(request_key, str) or not request_key.strip():
                        raise ValueError("trusted_ingress_required")
                    data = await self.service.run(name, args, request_key)
                else:
                    raise ValueError("unknown_tool")
                result = {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}], "isError": False}
            else:
                return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "Method not found"}}
            return {"jsonrpc": "2.0", "id": mid, "result": result}
        except (CoreError, CoreUnavailable) as error:
            return {"jsonrpc": "2.0", "id": mid, "error": {
                "code": -32000, "message": "Core request unavailable or rejected",
                "data": {"code": error.code if isinstance(error, CoreError) else "CORE_UNAVAILABLE"}}}
        except (ValueError, LookupError, TypeError):
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": "Invalid or unavailable research request"}}


if __name__ == '__main__':
    from adapters.resources.mcp_bootstrap import main
    from adapters.public_research.mcp_server import ResearchMCPServer as Handler
    raise SystemExit(main(Handler, scopes=('default', 'secretary', 'frugal')))
