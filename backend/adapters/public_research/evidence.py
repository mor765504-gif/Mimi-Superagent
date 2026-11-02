"""Conservative evidence normalization. Model confidence never verifies a claim."""
import hashlib
import ipaddress
from datetime import datetime, timezone
from urllib.parse import urlsplit


def public_url(url, domains=()):
    if not isinstance(url, str):
        return False
    try:
        p = urlsplit(url)
        host = (p.hostname or "").lower().rstrip(".")
        if p.scheme not in ("https", "http") or p.username or p.password or not host or p.port not in (None, 80, 443):
            return False
        try:
            if not ipaddress.ip_address(host).is_global:
                return False
        except ValueError:
            if "." not in host or host.endswith((".local", ".localhost", ".internal")):
                return False
        return not domains or any(host == d or host.endswith("." + d) for d in domains)
    except ValueError:
        return False


def source(url, origin, locator, title=None, excerpt=None, **extra):
    return dict(source_id=hashlib.sha256((url + str(locator)).encode()).hexdigest()[:24],
                origin=origin, url=url, title=title, retrieved_at=datetime.now(timezone.utc).isoformat(),
                locator=locator, excerpt_hash=hashlib.sha256(excerpt.encode()).hexdigest() if excerpt is not None else None,
                verification_level="excerpt_matched" if excerpt is not None else "source_linked", **extra)


def normalize(result, domains=()):
    if not isinstance(result.payload, dict) or not isinstance(result.sources, (tuple, list)) or len(result.sources) > 100:
        raise ValueError("invalid_evidence_shape")
    raw_claims = result.payload.get("claims", [])
    if not isinstance(raw_claims, list) or len(raw_claims) > 100:
        raise ValueError("invalid_claims_shape")
    if not isinstance(result.unknowns, (list, tuple)) or any(not isinstance(x, str) for x in result.unknowns):
        raise ValueError("invalid_unknowns")
    sources, gaps = [], list(result.unknowns)
    for raw in result.sources:
        if not isinstance(raw, dict) or not public_url(raw.get("url"), domains):
            gaps.append("source_rejected_by_public_domain_policy")
            continue
        # An annotation supplied by a model is not a fetched page or matched excerpt.
        s = source(raw["url"], "provider_annotation", raw.get("locator") or raw["url"], raw.get("title"))
        s["source_id"] = str(raw.get("source_id") or s["source_id"])
        if any(x["source_id"] == s["source_id"] for x in sources):
            gaps.append("duplicate_source_id")
            continue
        sources.append(s)
    ids = {s["source_id"] for s in sources}
    claims = []
    for raw in raw_claims:
        if not isinstance(raw, dict) or not isinstance(raw.get("claim"), str) or not isinstance(raw.get("source_ids", []), list):
            raise ValueError("invalid_claim")
        if any(not isinstance(x, str) for x in raw.get("source_ids", [])):
            raise ValueError("invalid_source_reference")
        refs = [x for x in raw.get("source_ids", []) if x in ids]
        qualification = raw.get("qualification", "unresolved")
        if not refs:
            qualification = "unresolved"
            gaps.append("claim_without_source")
        elif qualification not in ("reported", "inferred", "unresolved"):
            qualification = "reported"
        if qualification == "unresolved":
            gaps.append("unresolved_claim")
        claims.append({"claim": raw["claim"], "source_ids": refs, "qualification": qualification})
    if not sources or not claims:
        gaps.append("insufficient_evidence_not_proof_of_absence")
    conflicts = result.payload.get("conflicts", [])
    if conflicts:
        gaps.append("conflicting_evidence")
    status = result.status if result.status in ("ok", "partial", "unknown", "failed") else "unknown"
    if not sources or not claims:
        status = "failed" if status == "failed" else "unknown"
    elif gaps and status == "ok":
        status = "partial"
    return {"execution_id": result.execution_id, "status": status, "claims": claims, "sources": sources,
            "conflicts": conflicts, "unknowns": list(dict.fromkeys(gaps)),
            "coverage": {"gaps": list(dict.fromkeys(gaps)), "exhaustive": False},
            "usage_refs": list(result.usage_refs), "errors": list(result.errors)}
