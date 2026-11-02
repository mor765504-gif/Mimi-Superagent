"""Bounded GitHub REST GETs via injected transport. Never sends data to web search.

Transport owns TLS, timeout, response byte limits and must NOT follow redirects
with Authorization. No real transport is selected implicitly.
"""
import base64
import binascii
import os
import re
from urllib.parse import quote, urlencode
from .evidence import source


class GitHubAdapter:
    def __init__(self, transport, allowlist=(), environ=None):
        self.transport = transport
        self.allowlist = {r.lower() for r in allowlist}
        self.environ = os.environ if environ is None else environ

    def _repo(self, repo, scope):
        if not isinstance(repo, str) or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo) or any(x in (".", "..") for x in repo.split("/")):
            raise ValueError("invalid_repository")
        if scope not in ("public", "owned"):
            raise ValueError("invalid_scope")
        if scope == "owned" and repo.lower() not in self.allowlist:
            raise PermissionError("repository_not_allowlisted")
        return "/repos/" + "/".join(quote(x, safe="") for x in repo.split("/"))

    def _get(self, path, scope):
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        # Public calls are deliberately unauthenticated: no accidental private search.
        if scope == "owned":
            token = self.environ.get("GITHUB_TOKEN")
            if token:
                headers["Authorization"] = "Bearer " + token
        try:
            response = self.transport.get("https://api.github.com" + path, headers=headers, timeout_s=15, max_bytes=1500000)
        except TimeoutError:
            return None, ["github_timeout_outcome_unknown"]
        except (OSError, ValueError):
            return None, ["github_transport_unavailable"]
        if response.status != 200:
            return None, ["github_http_" + str(response.status)]
        if not isinstance(response.body, dict):
            return None, ["github_invalid_response"]
        return response.body, []

    def search_repositories(self, query, page=1, per_page=20, scope="public"):
        if scope != "public":
            raise PermissionError("owned_search_requires_exact_repository")
        if not isinstance(query, str) or not 0 < len(query) <= 1000 or type(page) is not int or not 1 <= page <= 50 or type(per_page) is not int or not 1 <= per_page <= 100:
            raise ValueError("invalid_search")
        data, gaps = self._get("/search/repositories?" + urlencode({"q": query + " is:public", "page": page, "per_page": per_page}), scope)
        if data is None:
            return {"status": "unknown", "repositories": [], "sources": [], "coverage_gaps": gaps, "next_page": None}
        items = data.get("items")
        if not isinstance(items, list):
            return {"status": "unknown", "repositories": [], "sources": [], "coverage_gaps": ["github_items_unknown"], "next_page": None}
        repositories, sources = [], []
        for item in items[:per_page]:
            if item.get("private") is not False:
                gaps.append("nonpublic_or_unknown_visibility_filtered")
                continue
            name = item.get("full_name")
            try:
                path = self._repo(name, "public")
            except ValueError:
                gaps.append("invalid_repository_record")
                continue
            url = "https://github.com/" + name
            repositories.append({"full_name": name, "url": url, "description": item.get("description")})
            sources.append(source("https://api.github.com" + path, "api_record", "$.full_name", name, name))
        total = data.get("total_count")
        if type(total) is not int:
            gaps.append("total_count_unknown")
        total = total if type(total) is int and total >= 0 else None
        more = type(total) is int and page * per_page < min(total, 1000)
        if more or data.get("incomplete_results") is not False:
            gaps.append("search_coverage_incomplete")
        if type(total) is int and total > 1000:
            gaps.append("github_search_1000_result_limit")
        if not repositories:
            gaps.append("no_matches_not_proof_of_absence")
        return {"status": "partial" if repositories and gaps else "ok" if repositories else "unknown",
                "repositories": repositories, "sources": sources, "coverage_gaps": gaps,
                "next_page": page + 1 if more and page < 50 else None, "total_count": total}

    def read_repository(self, full_name, scope="public"):
        path = self._repo(full_name, scope)
        data, gaps = self._get(path, scope)
        if data is None:
            return {"status": "unknown", "sources": [], "coverage_gaps": gaps}
        if data.get("private") is not False and scope != "owned":
            return {"status": "unknown", "sources": [], "coverage_gaps": ["private_or_unknown_visibility_requires_allowlist"]}
        if str(data.get("full_name", "")).lower() != full_name.lower():
            return {"status": "unknown", "sources": [], "coverage_gaps": ["repository_identity_mismatch"]}
        metadata = {k: data.get(k) for k in ("full_name", "description", "private", "default_branch", "updated_at")}
        return {"status": "ok", "metadata": metadata, "sources": [source("https://api.github.com" + path, "api_record", "$", full_name)], "coverage_gaps": []}

    def read_file(self, full_name, path, ref, scope="public", is_cancelled=lambda: False):
        base = self._repo(full_name, scope)
        if not isinstance(path, str) or not 0 < len(path) <= 2000 or path.startswith("/") or any(p in ("", ".", "..") for p in path.split("/")) or "\\" in path:
            raise ValueError("invalid_file_path")
        if not isinstance(ref, str) or not 0 < len(ref) <= 256 or any(ord(c) < 32 for c in ref):
            raise ValueError("exact_ref_required")
        if is_cancelled():
            return {"status": "unknown", "sources": [], "coverage_gaps": ["cancelled"]}
        metadata = self.read_repository(full_name, scope)
        if metadata["status"] != "ok":
            return metadata
        api = base + "/contents/" + quote(path, safe="/") + "?" + urlencode({"ref": ref})
        if is_cancelled():
            return {"status": "unknown", "sources": [], "coverage_gaps": ["cancelled"]}
        data, gaps = self._get(api, scope)
        def unsupported(reason):
            return {"status": "unknown", "unsupported": reason, "sources": [], "coverage_gaps": [reason]}
        if data is None:
            return {"status": "unknown", "sources": [], "coverage_gaps": gaps}
        if data.get("type") != "file" or data.get("encoding") != "base64":
            return unsupported("unsupported_file_type_or_encoding")
        size = data.get("size")
        if type(size) is not int or size < 0:
            return unsupported("file_size_unknown")
        if size > 200000:
            return unsupported("large_file_unsupported")
        try:
            encoded = data["content"]
            if not isinstance(encoded, str) or len(encoded) > 300000:
                return unsupported("large_file_unsupported")
            raw = base64.b64decode("".join(encoded.split()), validate=True)
            text = raw.decode("utf-8")
        except (KeyError, ValueError, UnicodeError, binascii.Error):
            return unsupported("binary_or_invalid_file_unsupported")
        if b"\x00" in raw or len(raw) > 200000:
            return unsupported("binary_or_large_file_unsupported")
        if len(raw) != size or data.get("path") != path or not isinstance(data.get("sha"), str):
            return unsupported("file_identity_or_size_mismatch")
        url = "https://api.github.com" + api
        evidence = source(url, "repository_file", "blob:" + data["sha"], path, text,
                          repo=full_name, path=path, ref=ref, blob_sha=data["sha"])
        return {"status": "ok", "metadata": metadata["metadata"], "files": [{"path": path, "ref": ref, "blob_sha": data["sha"], "text": text}],
                "sources": [evidence], "coverage_gaps": ["only_requested_file_read"]}
