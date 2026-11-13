"""Orchestration outside Core transactions; storage is a host-bound port."""
from .web import public_arguments


def github_arguments(args):
    allowed = {"query", "repo", "ref", "path", "scope", "page", "per_page"}
    if not isinstance(args, dict) or set(args) - allowed:
        raise ValueError("invalid_github_arguments")
    if bool(args.get("query")) == bool(args.get("repo")):
        raise ValueError("query_or_repository_required")
    if args.get("scope", "public") not in ("public", "owned"):
        raise ValueError("invalid_scope")
    if args.get("query") and (set(args) & {"path", "ref"}):
        raise ValueError("file_requires_repository")
    if args.get("path") and not args.get("ref"):
        raise ValueError("exact_ref_required")
    if args.get("ref") and not args.get("path"):
        raise ValueError("file_path_required")
    return dict(args, scope=args.get("scope", "public"))


class PublicResearchService:
    def __init__(self, persistence, web, github):
        self.persistence, self.web, self.github = persistence, web, github

    async def run(self, operation, arguments, request_key):
        if operation == "research_public":
            args = public_arguments(arguments)
        elif operation == "inspect_github":
            args = github_arguments(arguments)
        else:
            raise ValueError("unknown_operation")
        request = self.persistence.create_research_request(operation, request_key, args)
        eid = request["execution_id"]
        try:
            # Generation zero has never acquired an attempt, so no provider call
            # could have started through this service. Claim it once, including
            # after a crash between durable request creation and begin_attempt.
            # Never advance an existing running generation: even missing usage
            # references cannot prove that its provider request was unsent.
            attempt = self.persistence.begin_attempt(eid, expected_generation=0)
        except ValueError as error:
            if str(error) != "stale_attempt":
                raise
            # Running/UNKNOWN needs reconciliation of the original attempt and
            # its possible billed effects by the recovery owner. This entry has
            # no proof of non-dispatch, and must preserve the saved result too.
            return self.persistence.read_research_result(eid)
        if not self.persistence.attempt_active(eid, **attempt):
            return self.persistence.read_research_result(eid)
        try:
            if operation == "research_public":
                result = await self.web.research(eid, args)
            else:
                scope = args["scope"]
                if args.get("query"):
                    result = self.github.search_repositories(args["query"], args.get("page", 1), args.get("per_page", 20), scope)
                elif args.get("path"):
                    result = self.github.read_file(args["repo"], args["path"], args["ref"], scope,
                                                   is_cancelled=lambda: not self.persistence.attempt_active(eid, **attempt))
                else:
                    result = self.github.read_repository(args["repo"], scope)
                gaps = result.pop("coverage_gaps", [])
                result.update(execution_id=eid, coverage={"gaps": gaps, "exhaustive": False}, unknowns=gaps, usage_refs=[])
                if gaps and result["status"] == "ok":
                    result["status"] = "partial"
        except (TimeoutError, OSError, ValueError, PermissionError, TypeError, KeyError):
            # Do not return provider exceptions (may contain tokens, private bodies).
            result = {"execution_id": eid, "status": "unknown", "claims": [], "sources": [],
                      "coverage": {"gaps": ["provider_unavailable_or_invalid_result"], "exhaustive": False},
                      "unknowns": ["provider_unavailable_or_invalid_result"], "usage_refs": []}
        self.persistence.record_usage_refs(eid, usage_refs=result.get("usage_refs", []), **attempt)
        if not self.persistence.attempt_active(eid, **attempt):
            return self.persistence.read_research_result(eid)
        try:
            self.persistence.record_research_result(eid, result=result, **attempt)
        except ValueError as error:
            if str(error) != "stale_attempt":
                raise
        return self.persistence.read_research_result(eid)

    def get_research_result(self, execution_id):
        return self.persistence.read_research_result(execution_id)
