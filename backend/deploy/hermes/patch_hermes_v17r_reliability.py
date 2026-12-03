#!/usr/bin/env python3
"""Version-checked idempotent reliability patches for pinned Hermes c07501ec (V17R-I0).

Never modifies tools/mcp_tool_handlers.py (REVIEWED_PATCH_SHA preserved).
Never edits pinned reference source in-place; applies only to an explicit
target copy (or disposable temp directory) and compiles every edited file.
"""
from __future__ import annotations

import argparse
from pathlib import Path

MARK = '# v17r-reliability-v1'


def _replace_once(source: str, old: str, new: str, path: str) -> str:
    if source.count(old) != 1:
        raise ValueError(f'unsupported Hermes reliability anchor in {path}: {old[:80]!r}')
    return source.replace(old, new, 1)


def _patch_tool_search_catalog(source: str) -> str:
    path = 'tools/tool_search_catalog.py'
    anchor = '_TOKEN_RE = re.compile(r"[A-Za-z0-9]+")'
    anchor_new = (
        '# v17r-reliability-v1: CJK unigram/bigram tokenization alongside English stems.\n'
        '_TOKEN_RE = re.compile(r"[A-Za-z0-9]+")\n'
        '_CJK_RUN_RE = re.compile(r"[\\u4e00-\\u9fff]+")'
    )
    tok_old = (
        'def _tokenize(text: str) -> List[str]:\n'
        '    """Lowercase alphanumeric tokens, Snowball-stemmed (English); shared by the index and\n'
        '    query paths so "issues" matches ``create_issue``."""\n'
        '    return [_stem(token.lower()) for token in _TOKEN_RE.findall(text)] if text else []'
    )
    tok_new = (
        'def _tokenize(text: str) -> List[str]:\n'
        '    """Lowercase alphanumeric Snowball stems plus CJK unigrams/bigrams for multilingual recall."""\n'
        '    if not text:\n'
        '        return []\n'
        '    tokens = [_stem(token.lower()) for token in _TOKEN_RE.findall(text)]\n'
        '    for run in _CJK_RUN_RE.findall(text):\n'
        '        if len(run) > 1:\n'
        '            tokens.extend(run[i:i + 2] for i in range(len(run) - 1))\n'
        '        else:\n'
        '            tokens.append(run)\n'
        '    return tokens'
    )
    search_old = (
        '    corpus_stats = corpus_stats or _corpus_stats(catalog)\n'
        '    doc_freq = corpus_stats[2]\n'
        '    gate = _gate_token(query_tokens, doc_freq, corpus_stats[3])\n'
        '    answerable = {t for t in query_tokens if doc_freq.get(t, 0) > 0}\n'
        '    required_terms = _required_term_coverage(len(answerable))\n'
        '    exact_name = query.strip().lower()'
    )
    search_new = (
        '    corpus_stats = corpus_stats or _corpus_stats(catalog)\n'
        '    doc_freq = corpus_stats[2]\n'
        '    answerable = {t for t in query_tokens if doc_freq.get(t, 0) > 0}\n'
        '    if _CJK_RUN_RE.search(query):\n'
        '        # v17r-reliability-v1: CJK natural sentences contain conversational df=0 filler tokens;\n'
        '        # gate on rarest answerable CJK bigram (if any) rather than failing on df=0 filler words.\n'
        '        if not answerable:\n'
        '            return []\n'
        '        cjk_bigrams = [t for t in answerable if len(t) == 2 and _CJK_RUN_RE.search(t)]\n'
        '        gate_pool = cjk_bigrams if cjk_bigrams else list(answerable)\n'
        '        gate = _gate_token(gate_pool, doc_freq, corpus_stats[3])\n'
        '        required_terms = 1 if cjk_bigrams else min(_required_term_coverage(len(answerable)), 2)\n'
        '    else:\n'
        '        gate = _gate_token(query_tokens, doc_freq, corpus_stats[3])\n'
        '        required_terms = _required_term_coverage(len(answerable))\n'
        '    exact_name = query.strip().lower()'
    )
    if MARK in source:
        if source.count(tok_new) != 1 or source.count('_CJK_RUN_RE') < 2:
            raise ValueError(f'partial {MARK} patch in {path}')
        return source
    source = _replace_once(source, anchor, anchor_new, path)
    source = _replace_once(source, tok_old, tok_new, path)
    source = _replace_once(source, search_old, search_new, path)
    return source


def _patch_prompt_builder(source: str) -> str:
    path = 'agent/prompt_builder.py'
    old = '"- Arithmetic, math, calculations → use terminal or execute_code\\n"'
    new = (
        '"# v17r-reliability-v1: avoid mandatory shell for trivial inline math and require verified page reads.\\n"\n'
        '    "- Multi-step, financial, or high-stakes calculations → use terminal or execute_code (answer simple inline arithmetic directly)\\n"\n'
        '    "- Web snippets/blocked reads → never compare or claim unverified page details when full web_extract/source body is unavailable\\n"'
    )
    if MARK in source:
        if source.count('answer simple inline arithmetic directly') != 1:
            raise ValueError(f'partial {MARK} patch in {path}')
        return source
    return _replace_once(source, old, new, path)


def _patch_conversation_compression(source: str) -> str:
    path = 'agent/conversation_compression.py'
    old = (
        'def _refresh_agent_tool_definitions(agent) -> bool:\n'
        '    """Rebuild agent.tools at the compaction commit boundary (the only moment config reaches a forever-session\'s\n'
        '    frozen tool schemas; the prompt cache is already invalid). Returns True when tools were added."""\n'
        '    from tools.mcp_tool_agent import refresh_agent_mcp_tools\n'
        '    added = refresh_agent_mcp_tools(agent, content_aware=True)'
    )
    new = (
        'def _refresh_agent_tool_definitions(agent) -> bool:\n'
        '    """Rebuild agent.tools at the compaction commit boundary (# v17r-reliability-v1)."""\n'
        '    from tools.mcp_tool_agent import refresh_agent_mcp_tools, reprobe_tool_availability\n'
        '    reprobe_tool_availability()\n'
        '    added = refresh_agent_mcp_tools(agent, content_aware=True)'
    )
    if MARK in source:
        if source.count('reprobe_tool_availability()') < 1:
            raise ValueError(f'partial {MARK} patch in {path}')
        return source
    return _replace_once(source, old, new, path)


def _patch_mcp_tool_agent(source: str) -> str:
    path = 'tools/mcp_tool_agent.py'
    old = (
        '        elif name and name in registered_names:\n'
        '            merged.append(entry)'
    )
    new = (
        '        elif name and name in registered_names:\n'
        '            # v17r-reliability-v1: do not retain tools whose live check_fn is False.\n'
        '            from tools.registry import registry as _reg, _check_fn_cached as _chk\n'
        '            _reg_entry = _reg.get_entry(name)\n'
        '            _cfn = getattr(_reg_entry, "check_fn", None) if _reg_entry is not None else None\n'
        '            if _cfn is None or _chk(_cfn):\n'
        '                merged.append(entry)'
    )
    if MARK in source:
        if source.count('_chk(_cfn)') != 1:
            raise ValueError(f'partial {MARK} patch in {path}')
        return source
    return _replace_once(source, old, new, path)


def _patch_mcp_schema_cache(source: str) -> str:
    path = 'tools/mcp_schema_cache.py'
    old = (
        '    ttl_ms = entry.get("ttl_ms")\n'
        '    written_at = entry.get("written_at")\n'
        '    expired = (isinstance(ttl_ms, (int, float)) and isinstance(written_at, (int, float))\n'
        '               and (time.time() - written_at) * 1000.0 >= float(ttl_ms))\n'
        '    return None if expired else entry\n'
        '\n'
        '\n'
        'def write_cache_entry(server_name: str, fingerprint: str, *, tools: List[dict],\n'
        '                      utility_tools: Optional[List[dict]] = None, ttl_ms: Optional[float] = None,\n'
        '                      cache_scope: Optional[str] = None) -> None:\n'
        '    """Persist tool schemas after a successful live connect. ``ttl_ms`` / ``cache_scope`` are\n'
        '    the server\'s ``tools/list`` SEP-2549 hints; ``written_at`` anchors TTL expiry."""\n'
        '    entry = {"fingerprint": fingerprint, "tools": tools, "utility_tools": utility_tools or []}\n'
        '    if isinstance(ttl_ms, (int, float)):\n'
        '        entry["ttl_ms"] = ttl_ms\n'
        '        entry["written_at"] = time.time()\n'
        '    if cache_scope:\n'
        '        entry["cache_scope"] = cache_scope\n'
        '    with _cache_lock:\n'
        '        data = _load_all()\n'
        '        # Write-through fires on every registration (reconnects, list_changed); skip the\n'
        '        # rewrite when the entry is byte-identical on disk. TTL\'d entries always rewrite:\n'
        '        # written_at must advance or the entry would expire at its ORIGINAL write time.\n'
        '        if "written_at" not in entry and data.get(server_name) == entry:\n'
        '            return'
    )
    new = (
        '    # v17r-reliability-v1: bound schema cache staleness even without server ttlMs.\n'
        '    import os as _os\n'
        '    _default_ttl_ms = float(_os.environ.get("HERMES_MCP_SCHEMA_CACHE_DEFAULT_TTL_MS", "300000"))\n'
        '    ttl_ms = entry.get("ttl_ms")\n'
        '    effective_ttl = float(ttl_ms) if isinstance(ttl_ms, (int, float)) else _default_ttl_ms\n'
        '    written_at = entry.get("written_at")\n'
        '    expired = (not isinstance(written_at, (int, float))\n'
        '               or (time.time() - written_at) * 1000.0 >= effective_ttl)\n'
        '    return None if expired else entry\n'
        '\n'
        '\n'
        'def write_cache_entry(server_name: str, fingerprint: str, *, tools: List[dict],\n'
        '                      utility_tools: Optional[List[dict]] = None, ttl_ms: Optional[float] = None,\n'
        '                      cache_scope: Optional[str] = None) -> None:\n'
        '    """Persist tool schemas after a successful live connect. Bounded default TTL prevents stale cold reuse."""\n'
        '    import os as _os\n'
        '    _default_ttl_ms = float(_os.environ.get("HERMES_MCP_SCHEMA_CACHE_DEFAULT_TTL_MS", "300000"))\n'
        '    effective_ttl = float(ttl_ms) if isinstance(ttl_ms, (int, float)) else _default_ttl_ms\n'
        '    entry = {\n'
        '        "fingerprint": fingerprint, "tools": tools, "utility_tools": utility_tools or [],\n'
        '        "ttl_ms": effective_ttl, "written_at": time.time(),\n'
        '    }\n'
        '    if cache_scope:\n'
        '        entry["cache_scope"] = cache_scope\n'
        '    with _cache_lock:\n'
        '        data = _load_all()\n'
        '        if "written_at" not in entry and data.get(server_name) == entry:\n'
        '            return'
    )
    if MARK in source:
        if source.count('HERMES_MCP_SCHEMA_CACHE_DEFAULT_TTL_MS') < 2:
            raise ValueError(f'partial {MARK} patch in {path}')
        return source
    return _replace_once(source, old, new, path)


def _patch_tool_result_storage(source: str) -> str:
    path = 'tools/tool_result_storage.py'
    old = (
        'def enforce_turn_budget(tool_messages: list[dict], env=None,\n'
        '                        config: BudgetConfig = DEFAULT_BUDGET) -> list[dict]:\n'
        '    """Layer 3: persist the largest non-persisted results first until the turn\'s aggregate is\n'
        '    under budget. Mutates the list in-place and returns it."""\n'
        '    sizes = [len(msg.get("content", "")) for msg in tool_messages]\n'
        '    total_size = sum(sizes)\n'
        '    candidates = [(i, size) for i, size in enumerate(sizes)\n'
        '                  if PERSISTED_OUTPUT_TAG not in tool_messages[i].get("content", "")]\n'
        '    if total_size <= config.turn_budget:\n'
        '        return tool_messages\n'
        '    for idx, size in sorted(candidates, key=lambda x: x[1], reverse=True):\n'
        '        if total_size <= config.turn_budget:\n'
        '            break\n'
        '        content = tool_messages[idx]["content"]\n'
        '        tool_use_id = tool_messages[idx].get("tool_call_id", f"budget_{idx}")\n'
        '        replacement = maybe_persist_tool_result(\n'
        '            content=content, tool_name=_BUDGET_TOOL_NAME, tool_use_id=tool_use_id,\n'
        '            env=env, config=config, threshold=0)\n'
        '        if replacement != content:\n'
        '            total_size += len(replacement) - size\n'
        '            tool_messages[idx]["content"] = replacement\n'
        '            logger.info("Budget enforcement: persisted tool result %s (%d chars)",\n'
        '                        tool_use_id, size)\n'
        '    return tool_messages'
    )
    new = (
        '# v17r-reliability-v1: safe multimodal sizing, read_file=inf bypass fix, untrusted wrapper preservation.\n'
        '_UNTRUSTED_WRAP_OUTER_RE = re.compile(\n'
        '    r"^(\\s*<untrusted_tool_result\\b[^>]*>\\s*\\n)(.*?)(\\n</untrusted_tool_result>\\s*)$", re.DOTALL\n'
        ')\n'
        '\n'
        '\n'
        'def _msg_content_size(content) -> int:\n'
        '    if isinstance(content, str):\n'
        '        return len(content)\n'
        '    if isinstance(content, list):\n'
        '        return sum(len(part.get("text", "")) for part in content if isinstance(part, dict) and isinstance(part.get("text"), str))\n'
        '    return len(str(content or ""))\n'
        '\n'
        '\n'
        'def enforce_turn_budget(tool_messages: list[dict], env=None,\n'
        '                        config: BudgetConfig = DEFAULT_BUDGET) -> list[dict]:\n'
        '    """Layer 3: persist largest non-pinned results first until aggregate is under budget."""\n'
        '    sizes = [_msg_content_size(msg.get("content", "")) for msg in tool_messages]\n'
        '    total_size = sum(sizes)\n'
        '    if total_size <= config.turn_budget:\n'
        '        return tool_messages\n'
        '    candidates = []\n'
        '    for i, size in enumerate(sizes):\n'
        '        msg = tool_messages[i]\n'
        '        content = msg.get("content", "")\n'
        '        tname = msg.get("name") or _BUDGET_TOOL_NAME\n'
        '        if config.resolve_threshold(tname) == float("inf"):\n'
        '            continue\n'
        '        if isinstance(content, str) and PERSISTED_OUTPUT_TAG in content:\n'
        '            continue\n'
        '        if isinstance(content, list) and any(isinstance(p, dict) and PERSISTED_OUTPUT_TAG in str(p.get("text", "")) for p in content):\n'
        '            continue\n'
        '        candidates.append((i, size))\n'
        '    for idx, size in sorted(candidates, key=lambda x: x[1], reverse=True):\n'
        '        if total_size <= config.turn_budget:\n'
        '            break\n'
        '        msg = tool_messages[idx]\n'
        '        content = msg["content"]\n'
        '        tname = msg.get("name") or _BUDGET_TOOL_NAME\n'
        '        tool_use_id = msg.get("tool_call_id", f"budget_{idx}")\n'
        '        if isinstance(content, str):\n'
        '            m = _UNTRUSTED_WRAP_OUTER_RE.match(content)\n'
        '            inner = m.group(2) if m else content\n'
        '            rep_inner = maybe_persist_tool_result(\n'
        '                content=inner, tool_name=tname, tool_use_id=tool_use_id,\n'
        '                env=env, config=config, threshold=0)\n'
        '            replacement = f"{m.group(1)}{rep_inner}{m.group(3)}" if (m and rep_inner != inner) else rep_inner\n'
        '            if replacement != content:\n'
        '                total_size += len(replacement) - size\n'
        '                msg["content"] = replacement\n'
        '                logger.info("Budget enforcement: persisted tool result %s (%d chars)", tool_use_id, size)\n'
        '        elif isinstance(content, list):\n'
        '            new_parts = []\n'
        '            changed = False\n'
        '            for pidx, part in enumerate(content):\n'
        '                if isinstance(part, dict) and part.get("type") == "text" and isinstance(part.get("text"), str) and part["text"]:\n'
        '                    m = _UNTRUSTED_WRAP_OUTER_RE.match(part["text"])\n'
        '                    inner = m.group(2) if m else part["text"]\n'
        '                    rep_inner = maybe_persist_tool_result(\n'
        '                        content=inner, tool_name=tname, tool_use_id=f"{tool_use_id}_p{pidx}",\n'
        '                        env=env, config=config, threshold=0)\n'
        '                    rep_part = f"{m.group(1)}{rep_inner}{m.group(3)}" if (m and rep_inner != inner) else rep_inner\n'
        '                    if rep_part != part["text"]:\n'
        '                        part = {**part, "text": rep_part}\n'
        '                        changed = True\n'
        '                new_parts.append(part)\n'
        '            if changed:\n'
        '                total_size += _msg_content_size(new_parts) - size\n'
        '                msg["content"] = new_parts\n'
        '                logger.info("Budget enforcement: persisted multimodal tool result %s (%d chars)", tool_use_id, size)\n'
        '    return tool_messages'
    )
    if MARK in source:
        if source.count('_UNTRUSTED_WRAP_OUTER_RE') < 1:
            raise ValueError(f'partial {MARK} patch in {path}')
        return source
    return _replace_once(source, old, new, path)


def _patch_tool_dispatch_helpers(source: str) -> str:
    path = 'agent/tool_dispatch_helpers.py'
    old = (
        '_UPSTREAM_ELISION_PATTERNS = (\n'
        '    re.compile(r"\\.\\.\\.\\s*\\d+\\s+more\\s+items?", re.IGNORECASE),\n'
        '    re.compile(r\'"has_more"\\s*:\\s*true\', re.IGNORECASE),\n'
        '    re.compile(r"saved to sandbox", re.IGNORECASE),\n'
        '    re.compile(r"data_preview", re.IGNORECASE),\n'
        ')\n'
        '# Tiny results can\'t hide an elided enumeration; markers for the sizes that matter sit in the first 64KB.\n'
        '_ELISION_SCAN_MIN_CHARS = 1_000'
    )
    new = (
        '# v17r-reliability-v1: include structured search_evidence continuation/truncation markers.\n'
        '_UPSTREAM_ELISION_PATTERNS = (\n'
        '    re.compile(r"\\.\\.\\.\\s*\\d+\\s+more\\s+items?", re.IGNORECASE),\n'
        '    re.compile(r\'"has_more"\\s*:\\s*true\', re.IGNORECASE),\n'
        '    re.compile(r\'"truncated"\\s*:\\s*true\', re.IGNORECASE),\n'
        '    re.compile(r\'"continuation"\\s*:\\s*\\{\', re.IGNORECASE),\n'
        '    re.compile(r"saved to sandbox", re.IGNORECASE),\n'
        '    re.compile(r"data_preview", re.IGNORECASE),\n'
        ')\n'
        '_ELISION_SCAN_MIN_CHARS = 32'
    )
    if MARK in source:
        if source.count('"continuation"') < 1:
            raise ValueError(f'partial {MARK} patch in {path}')
        return source
    return _replace_once(source, old, new, path)


def _patch_web_result_cache(source: str) -> str:
    path = 'tools/web_result_cache.py'
    old_get = '    return {"url": url, "title": entry.get("title", ""), "content": content, "error": None, "cached": True}'
    new_get = (
        '    # v17r-reliability-v1: expose fetched_at and content_sha256 on cached extract hits.\n'
        '    return {\n'
        '        "url": url, "title": entry.get("title", ""), "content": content, "error": None,\n'
        '        "cached": True, "fetched_at": entry.get("fetched_at"),\n'
        '        "content_sha256": entry.get("content_sha256") or hashlib.sha256(content.encode("utf-8", "replace")).hexdigest(),\n'
        '    }'
    )
    old_put = (
        '            index[_url_digest(url, format, provider)] = {\n'
        '                "url": url, "file": str(file_path), "title": title or "", "fetched_at": time.time(),\n'
        '            }'
    )
    new_put = (
        '            index[_url_digest(url, format, provider)] = {\n'
        '                "url": url, "file": str(file_path), "title": title or "", "fetched_at": time.time(),\n'
        '                "content_sha256": hashlib.sha256(content.encode("utf-8", "replace")).hexdigest(),\n'
        '            }'
    )
    if MARK in source:
        if source.count('"content_sha256"') < 2:
            raise ValueError(f'partial {MARK} patch in {path}')
        return source
    source = _replace_once(source, old_get, new_get, path)
    source = _replace_once(source, old_put, new_put, path)
    return source


def _patch_web_tools_extract(source: str) -> str:
    path = 'tools/web_tools_extract.py'
    old_imp = 'import asyncio\nimport json'
    new_imp = 'import asyncio\nimport hashlib\nimport json\nimport time'
    old_ret = (
        '    requested = set(fetch_urls)\n'
        '    for fetched in results:\n'
        '        meta = fetched.get("metadata")\n'
        '        source = meta.get("sourceURL") if isinstance(meta, dict) else None\n'
        '        url = next((u for u in (fetched.get("url"), source) if u in requested), None)\n'
        '        _content = fetched.get("raw_content", "") or fetched.get("content", "")\n'
        '        if url and _content and not fetched.get("error"):\n'
        '            extract_cache_put(url, _content, fetched.get("title", ""), format=format, provider=provider.name)\n'
        '    return results\n'
        '\n'
        '\n'
        'async def _extract_safe_urls(provider, safe_urls: List[str], format: Optional[str]) -> List[dict]:'
    )
    new_ret = (
        '    # v17r-reliability-v1: stamp live fetched provenance alongside cache writes.\n'
        '    now_ts = time.time()\n'
        '    requested = set(fetch_urls)\n'
        '    for fetched in results:\n'
        '        meta = fetched.get("metadata")\n'
        '        source = meta.get("sourceURL") if isinstance(meta, dict) else None\n'
        '        url = next((u for u in (fetched.get("url"), source) if u in requested), None)\n'
        '        _content = fetched.get("raw_content", "") or fetched.get("content", "")\n'
        '        fetched.setdefault("cached", False)\n'
        '        fetched.setdefault("fetched_at", now_ts)\n'
        '        if _content:\n'
        '            fetched.setdefault("content_sha256", hashlib.sha256(str(_content).encode("utf-8", "replace")).hexdigest())\n'
        '        if url and _content and not fetched.get("error"):\n'
        '            extract_cache_put(url, _content, fetched.get("title", ""), format=format, provider=provider.name)\n'
        '    return results\n'
        '\n'
        '\n'
        'async def _extract_safe_urls(provider, safe_urls: List[str], format: Optional[str], fresh: bool = False) -> List[dict]:'
    )
    old_hit = '        hit = extract_cache_get(url, format=format, provider=provider.name) if _policy_block is None else None'
    new_hit = '        hit = None if fresh else (extract_cache_get(url, format=format, provider=provider.name) if _policy_block is None else None)'
    if MARK in source:
        if source.count('fresh: bool = False') != 1:
            raise ValueError(f'partial {MARK} patch in {path}')
        return source
    source = _replace_once(source, old_imp, new_imp, path)
    source = _replace_once(source, old_ret, new_ret, path)
    source = _replace_once(source, old_hit, new_hit, path)
    return source


def _patch_web_tools_truncate(source: str) -> str:
    path = 'tools/web_tools_truncate.py'
    old = (
        '        {\n'
        '            "url": r.get("url", ""), "title": r.get("title", ""), "content": r.get("content", ""),\n'
        '            "error": r.get("error"),\n'
        '            **({"blocked_by_policy": r["blocked_by_policy"]} if "blocked_by_policy" in r else {}),\n'
        '        }'
    )
    new = (
        '        {\n'
        '            # v17r-reliability-v1: retain cache/freshness provenance fields.\n'
        '            "url": r.get("url", ""), "title": r.get("title", ""), "content": r.get("content", ""),\n'
        '            "error": r.get("error"),\n'
        '            **({"blocked_by_policy": r["blocked_by_policy"]} if "blocked_by_policy" in r else {}),\n'
        '            **({"cached": r["cached"]} if "cached" in r else {}),\n'
        '            **({"fetched_at": r["fetched_at"]} if "fetched_at" in r else {}),\n'
        '            **({"content_sha256": r["content_sha256"]} if "content_sha256" in r else {}),\n'
        '        }'
    )
    if MARK in source:
        if source.count('# v17r-reliability-v1: retain cache/freshness provenance fields.') != 1:
            raise ValueError(f'partial {MARK} patch in {path}')
        return source
    return _replace_once(source, old, new, path)


def _patch_web_tools(source: str) -> str:
    path = 'tools/web_tools.py'
    old_sig = 'async def web_extract_tool(urls: List[Any], format: str = None, char_limit: Optional[int] = None) -> str:'
    new_sig = '# v17r-reliability-v1: optional fresh=True cache bypass.\nasync def web_extract_tool(urls: List[Any], format: str = None, char_limit: Optional[int] = None, fresh: bool = False) -> str:'
    old_disp = '            results = await _extract_safe_urls(provider, safe_urls, format)'
    new_disp = '            results = await _extract_safe_urls(provider, safe_urls, format, fresh=bool(fresh))'
    old_schema = (
        '            "char_limit": {\n'
        '                "type": "integer",\n'
        '                "description": "Optional per-page character budget sent back (default 15000). Pages larger than this are head+tail truncated with the full text stored to disk. Raise it when you need more of a long page inline.",\n'
        '                "minimum": 2000\n'
        '            }'
    )
    new_schema = (
        '            "char_limit": {\n'
        '                "type": "integer",\n'
        '                "description": "Optional per-page character budget sent back (default 15000). Pages larger than this are head+tail truncated with the full text stored to disk. Raise it when you need more of a long page inline.",\n'
        '                "minimum": 2000\n'
        '            },\n'
        '            "fresh": {\n'
        '                "type": "boolean",\n'
        '                "description": "Bypass local extract cache and fetch a fresh live copy."\n'
        '            }'
    )
    old_reg = (
        '    handler=lambda args, **kw: web_extract_tool(\n'
        '        args.get("urls", [])[:5] if isinstance(args.get("urls"), list) else [], "markdown",\n'
        '        char_limit=args.get("char_limit"),\n'
        '    ),'
    )
    new_reg = (
        '    handler=lambda args, **kw: web_extract_tool(\n'
        '        args.get("urls", [])[:5] if isinstance(args.get("urls"), list) else [], "markdown",\n'
        '        char_limit=args.get("char_limit"),\n'
        '        fresh=bool(args.get("fresh", False)),\n'
        '    ),'
    )
    if MARK in source:
        if source.count('fresh=bool(fresh)') != 1:
            raise ValueError(f'partial {MARK} patch in {path}')
        return source
    source = _replace_once(source, old_sig, new_sig, path)
    source = _replace_once(source, old_disp, new_disp, path)
    source = _replace_once(source, old_schema, new_schema, path)
    source = _replace_once(source, old_reg, new_reg, path)
    return source


def _patch_context_compressor(source: str) -> str:
    path = 'agent/context_compressor.py'
    # 0. Protect trailing unconsumed parallel tool-result batches at _prune_boundary itself.
    old_prune_b = (
        '    def _prune_boundary(\n'
        '        self, result: List[Dict[str, Any]], protect_tail_count: int, protect_tail_tokens: int | None,\n'
        '    ) -> int:\n'
        '        """First index of the protected tail; token budget (when given) beats the count floor."""\n'
        '        if protect_tail_tokens is None or protect_tail_tokens <= 0:\n'
        '            return len(result) - protect_tail_count\n'
        '        # Token-budget walk; cap the message-count floor like tail-cut so a bulky recent run stays prunable.\n'
        '        min_protect = min(protect_tail_count, len(result), _MAX_TAIL_MESSAGE_FLOOR)\n'
        '        boundary, _ = self._walk_tail_budget(result, 0, protect_tail_tokens, min_protect, cut_at_break=True)\n'
        '        # Apply the floor in count-space: `max` in index-space would invert (smaller index = MORE protected).\n'
        '        return min(boundary, len(result) - min_protect)'
    )
    new_prune_b = (
        '    def _prune_boundary(\n'
        '        self, result: List[Dict[str, Any]], protect_tail_count: int, protect_tail_tokens: int | None,\n'
        '    ) -> int:\n'
        '        """First index of the protected tail; never split trailing unconsumed parallel tool results."""\n'
        '        _unconsumed_b = len(result)\n'
        '        _bj = len(result) - 1\n'
        '        while _bj >= 0 and result[_bj].get("role") == "tool":\n'
        '            _unconsumed_b = _bj\n'
        '            _bj -= 1\n'
        '        if _unconsumed_b == len(result) or _bj < 0 or result[_bj].get("role") != "assistant" or not result[_bj].get("tool_calls"):\n'
        '            _unconsumed_b = len(result)\n'
        '        if protect_tail_tokens is None or protect_tail_tokens <= 0:\n'
        '            return min(len(result) - protect_tail_count, _unconsumed_b)\n'
        '        min_protect = min(protect_tail_count, len(result), _MAX_TAIL_MESSAGE_FLOOR)\n'
        '        boundary, _ = self._walk_tail_budget(result, 0, protect_tail_tokens, min_protect, cut_at_break=True)\n'
        '        return min(boundary, len(result) - min_protect, _unconsumed_b)'
    )
    # 1. Protect trailing unconsumed parallel tool results from pressure demotion.
    old_demote = (
        '        if demote_end <= prune_boundary or _protected_region_tokens() <= soft_ceiling:\n'
        '            return 0\n'
        '        for i in range(start, demote_end):\n'
        '            _shrink_at(i)\n'
        '            if _protected_region_tokens() <= soft_ceiling:\n'
        '                break\n'
        '        # If the recent floor is still dominated by huge tool bodies, demote all but the newest.\n'
        '        if _protected_region_tokens() > soft_ceiling:\n'
        '            last_tool_idx = next((i for i in range(len(result) - 1, -1, -1) if result[i].get("role") == "tool"), None)\n'
        '            for i in (i for i in range(start, len(result)) if i != last_tool_idx):\n'
        '                _shrink_at(i)\n'
        '            # Last resort: the newest body alone may exceed the soft budget; summarize it.\n'
        '            if (\n'
        '                last_tool_idx is not None and last_tool_idx >= prune_boundary and _protected_region_tokens() > soft_ceiling\n'
        '            ) and self._demote_tool_result_at(result, last_tool_idx, call_id_to_tool, min_prune_chars):\n'
        '                demoted += 1\n'
        '                pressure_hits += 1'
    )
    new_demote = (
        '        # v17r-reliability-v1: protect unconsumed trailing parallel tool-result batches.\n'
        '        _unconsumed_start = len(result)\n'
        '        _j = len(result) - 1\n'
        '        while _j >= 0 and result[_j].get("role") == "tool":\n'
        '            _unconsumed_start = _j\n'
        '            _j -= 1\n'
        '        if _unconsumed_start == len(result) or _j < 0 or result[_j].get("role") != "assistant" or not result[_j].get("tool_calls"):\n'
        '            _unconsumed_start = len(result)\n'
        '        if demote_end <= prune_boundary or _protected_region_tokens() <= soft_ceiling:\n'
        '            return 0\n'
        '        for i in range(start, min(demote_end, _unconsumed_start)):\n'
        '            _shrink_at(i)\n'
        '            if _protected_region_tokens() <= soft_ceiling:\n'
        '                break\n'
        '        if _protected_region_tokens() > soft_ceiling:\n'
        '            last_tool_idx = next((i for i in range(len(result) - 1, -1, -1) if result[i].get("role") == "tool"), None)\n'
        '            for i in (i for i in range(start, _unconsumed_start) if i != last_tool_idx):\n'
        '                _shrink_at(i)'
    )
    # 2. Thread withdrawn_keys from memory_context into fallback summary so Compaction #2 fallback never resurrects retracted rules.
    old_fb_sig = (
        '    def _build_static_fallback_summary(\n'
        '        self, turns_to_summarize: List[Dict[str, Any]], reason: str | None = None,\n'
        '    ) -> str:'
    )
    new_fb_sig = (
        '    def _build_static_fallback_summary(\n'
        '        self, turns_to_summarize: List[Dict[str, Any]], reason: str | None = None,\n'
        '        memory_context: str | None = None,\n'
        '    ) -> str:'
    )
    old_fb_ret = (
        '        if self._previous_summary:\n'
        '            previous_summary = redact_sensitive_text(self._previous_summary.strip())'
    )
    new_fb_ret = (
        '        _withdrawn_terms = set()\n'
        '        if memory_context:\n'
        '            try:\n'
        '                _mc = json.loads(memory_context)\n'
        '                if isinstance(_mc, dict):\n'
        '                    for _wk in (_mc.get("withdrawn_keys") or []):\n'
        '                        if isinstance(_wk, str) and _wk:\n'
        '                            _withdrawn_terms.add(_wk)\n'
        '            except Exception:\n'
        '                pass\n'
        '        if self._previous_summary:\n'
        '            previous_summary = redact_sensitive_text(self._previous_summary.strip())\n'
        '            if _withdrawn_terms:\n'
        '                previous_summary = "\\n".join(\n'
        '                    ln for ln in previous_summary.splitlines()\n'
        '                    if not any(t in ln or t.split(":", 1)[-1].upper() in ln for t in _withdrawn_terms)\n'
        '                )'
    )
    old_fb_wrap = (
        '    def _fallback_summary_for_window(\n'
        '        self, telemetry: Dict[str, Any], turns_to_summarize: List[Dict[str, Any]],\n'
        '        n_dropped: int, feasibility_skip: bool,\n'
        '    ) -> str:'
    )
    new_fb_wrap = (
        '    def _fallback_summary_for_window(\n'
        '        self, telemetry: Dict[str, Any], turns_to_summarize: List[Dict[str, Any]],\n'
        '        n_dropped: int, feasibility_skip: bool, memory_context: str | None = None,\n'
        '    ) -> str:'
    )
    old_fb_call_inner = (
        '        return self._build_static_fallback_summary(\n'
        '            turns_to_summarize,\n'
        '            # A stale error from an earlier failure must not be embedded in a feasibility-skip fallback.\n'
        '            reason=None if feasibility_skip else self._last_summary_error,\n'
        '        )'
    )
    new_fb_call_inner = (
        '        return self._build_static_fallback_summary(\n'
        '            turns_to_summarize,\n'
        '            reason=None if feasibility_skip else self._last_summary_error,\n'
        '            memory_context=memory_context,\n'
        '        )'
    )
    old_fb_call = (
        '        if not summary:\n'
        '            summary = self._fallback_summary_for_window(\n'
        '                telemetry, turns_to_summarize, compress_end - compress_start, feasibility_skip,\n'
        '            )'
    )
    new_fb_call = (
        '        if not summary:\n'
        '            summary = self._fallback_summary_for_window(\n'
        '                telemetry, turns_to_summarize, compress_end - compress_start, feasibility_skip,\n'
        '                memory_context=memory_context,\n'
        '            )'
    )
    if MARK in source:
        if source.count('_unconsumed_start') < 2 or source.count('_withdrawn_terms') < 1 or source.count('_unconsumed_b') < 2:
            raise ValueError(f'partial {MARK} patch in {path}')
        return source
    for old, new in (
        (old_prune_b, new_prune_b),
        (old_demote, new_demote),
        (old_fb_sig, new_fb_sig),
        (old_fb_ret, new_fb_ret),
        (old_fb_wrap, new_fb_wrap),
        (old_fb_call_inner, new_fb_call_inner),
        (old_fb_call, new_fb_call),
    ):
        source = _replace_once(source, old, new, path)
    return source


def _patch_hermes_state_compression(source: str) -> str:
    path = 'hermes_state_compression.py'
    old = (
        '        while current.get("end_reason") == "compression":\n'
        '            rows = self._read_all(\n'
        '                """\n'
        '                SELECT * FROM sessions\n'
        '                WHERE parent_session_id = ?\n'
        '                ORDER BY started_at ASC\n'
        '                """, (current["id"],))\n'
        '            next_child = next((dict(row) for row in rows if self._is_compression_child_row(dict(row))), None)'
    )
    new = (
        '        # v17r-reliability-v1: align child selection with _CHAIN_STEP_SQL.\n'
        '        while current.get("end_reason") == "compression":\n'
        '            with self._read_ctx() as conn:\n'
        '                step_row = conn.execute(_CHAIN_STEP_SQL, (current["id"],)).fetchone()\n'
        '            next_child = self.get_session(step_row["id"]) if step_row is not None else None\n'
        '            if next_child is not None and not self._is_compression_child_row(next_child):\n'
        '                next_child = None'
    )
    if MARK in source:
        if source.count('conn.execute(_CHAIN_STEP_SQL, (current["id"],))') != 1:
            raise ValueError(f'partial {MARK} patch in {path}')
        return source
    return _replace_once(source, old, new, path)


def _patch_registry(source: str) -> str:
    path = 'tools/registry.py'
    old = (
        '    with _check_fn_cache_lock:\n'
        '        _prune_check_fn_caches(now)  # leaves only entries within TTL\n'
        '        cached = _check_fn_cache.get(cache_key)\n'
        '        if cached is not None:\n'
        '            return cached[1]\n'
        '    exc_info = None\n'
        '    try:\n'
        '        value, outcome = bool(fn()), "returned False"\n'
        '    except Exception as exc:\n'
        '        # Keep the exception for the verdict log below (emitted outside this block, where\n'
        '        # ``exc_info=True`` would resolve to nothing): a check_fn that raises is a bug in the probe\n'
        '        # or its resolver, and a bare "raised" verdict reads as "nothing configured" (#87950).\n'
        '        value, outcome, exc_info = False, "raised", exc'
    )
    new = (
        '    # v17r-reliability-v1: single-flight + bounded executor + negative TTL cache on check_fn probes.\n'
        '    import concurrent.futures as _cf, os as _os, time as _time\n'
        '    _inflight_map = globals().setdefault("_v17r_check_fn_inflight", {})\n'
        '    _neg_cache = globals().setdefault("_v17r_check_fn_neg_cache", {})\n'
        '    _neg_ttl_s = max(0.05, float(_os.environ.get("HERMES_CHECK_FN_NEG_TTL_S", "30.0")))\n'
        '    _max_workers = max(1, int(_os.environ.get("HERMES_CHECK_FN_MAX_WORKERS", "4")))\n'
        '    _is_leader = False\n'
        '    _ev = None\n'
        '    with _check_fn_cache_lock:\n'
        '        _prune_check_fn_caches(now)\n'
        '        cached = _check_fn_cache.get(cache_key)\n'
        '        if cached is not None:\n'
        '            return cached[1]\n'
        '        _neg_exp = _neg_cache.get(cache_key)\n'
        '        if _neg_exp is not None:\n'
        '            if _time.monotonic() < _neg_exp:\n'
        '                return False\n'
        '            _neg_cache.pop(cache_key, None)\n'
        '        _executor = globals().get("_v17r_check_fn_executor")\n'
        '        if _executor is None:\n'
        '            _executor = _cf.ThreadPoolExecutor(max_workers=_max_workers, thread_name_prefix="v17r-check-fn")\n'
        '            globals()["_v17r_check_fn_executor"] = _executor\n'
        '        _ev = _inflight_map.get(cache_key)\n'
        '        if _ev is None:\n'
        '            _ev = {"event": threading.Event(), "value": False, "outcome": "returned False", "exc": None}\n'
        '            _inflight_map[cache_key] = _ev\n'
        '            _is_leader = True\n'
        '    _timeout_s = float(_os.environ.get("HERMES_CHECK_FN_TIMEOUT_S", "0.5"))\n'
        '    if not _is_leader:\n'
        '        _ev["event"].wait(timeout=_timeout_s)\n'
        '        if _ev["event"].is_set():\n'
        '            with _check_fn_cache_lock:\n'
        '                cached = _check_fn_cache.get(cache_key)\n'
        '                if cached is not None:\n'
        '                    return cached[1]\n'
        '        return bool(_ev.get("value", False))\n'
        '    _done = _ev["event"]\n'
        '    def _run_probe():\n'
        '        try:\n'
        '            _ev["value"] = bool(fn())\n'
        '            _ev["outcome"] = "returned False"\n'
        '        except Exception as exc:\n'
        '            _ev["value"], _ev["outcome"], _ev["exc"] = False, "raised", exc\n'
        '        finally:\n'
        '            _done.set()\n'
        '    _executor.submit(_run_probe)\n'
        '    _timed_out = not _done.wait(timeout=_timeout_s)\n'
        '    if _timed_out:\n'
        '        _ev["value"], _ev["outcome"], _ev["exc"] = False, "timed_out", TimeoutError("check_fn_timeout")\n'
        '        _done.set()\n'
        '    with _check_fn_cache_lock:\n'
        '        if _timed_out:\n'
        '            _neg_cache[cache_key] = _time.monotonic() + _neg_ttl_s\n'
        '        else:\n'
        '            _neg_cache.pop(cache_key, None)\n'
        '        if _inflight_map.get(cache_key) is _ev:\n'
        '            _inflight_map.pop(cache_key, None)\n'
        '    value, outcome, exc_info = _ev["value"], _ev["outcome"], _ev["exc"]'
    )
    if MARK in source:
        if '_v17r_check_fn_executor' in source and '_v17r_check_fn_neg_cache' in source:
            return source
        if source.count('_v17r_check_fn_inflight') != 1:
            raise ValueError(f'partial {MARK} patch in {path}')
        # Upgrade earlier v17r patch cleanly
        legacy_head = '    # v17r-reliability-v1: single-flight + bounded timeout on check_fn probes.\n'
        legacy_tail = '    value, outcome, exc_info = _ev["value"], _ev["outcome"], _ev["exc"]'
        start_idx = source.find(legacy_head)
        end_idx = source.find(legacy_tail, start_idx) if start_idx >= 0 else -1
        if start_idx < 0 or end_idx < 0:
            raise ValueError(f'partial {MARK} patch in {path}')
        return source[:start_idx] + new + source[end_idx + len(legacy_tail):]
    return _replace_once(source, old, new, path)


def _patch_mcp_tool_discovery(source: str) -> str:
    path = 'tools/mcp_tool_discovery.py'
    old = '    for _ in range(_core._MCP_DISCOVERY_LOCK_MAX_RETRIES):'
    new = (
        '    # v17r-reliability-v1: cap discovery lock wait so startup never stalls for minutes.\n'
        '    import os as _os\n'
        '    _max_retries = min(int(getattr(_core, "_MCP_DISCOVERY_LOCK_MAX_RETRIES", 8)), int(_os.environ.get("HERMES_MCP_DISCOVERY_LOCK_MAX_RETRIES", "8")))\n'
        '    for _ in range(_max_retries):'
    )
    if MARK in source:
        if source.count('HERMES_MCP_DISCOVERY_LOCK_MAX_RETRIES') != 1:
            raise ValueError(f'partial {MARK} patch in {path}')
        return source
    return _replace_once(source, old, new, path)


def _patch_run_notifications(source: str) -> str:
    path = 'gateway/run_notifications.py'
    old = '        shown = entries[:10]'
    new = (
        '        # v17r-reliability-v1: keep full pending notifications without silent truncation.\n'
        '        shown = list(entries)'
    )
    if MARK in source:
        if 'shown = entries[:64]' in source:
            return source.replace(
                '        # v17r-reliability-v1: avoid truncating 15+ parallel completions at 10.\n'
                '        shown = entries[:64]',
                new,
                1,
            )
        if source.count('shown = list(entries)') != 1:
            raise ValueError(f'partial {MARK} patch in {path}')
        return source
    return _replace_once(source, old, new, path)


def _patch_async_delegation(source: str) -> str:
    path = 'tools/async_delegation.py'
    old = (
        '    with _records_lock:\n'
        '        record = _records.get(delegation_id)\n'
        '        if record is None or record.get("status") not in _ACTIVE_STATES:\n'
        '            return\n'
        '        record["status"] = "finalizing"'
    )
    new = (
        '    # v17r-reliability-v1: require attempt_id/generation match before superseding stalled records.\n'
        '    _loc = locals()\n'
        '    _inc_attempt = _loc.get("attempt_id")\n'
        '    _inc_gen = _loc.get("generation")\n'
        '    if _inc_attempt is None and isinstance(_loc.get("result"), dict):\n'
        '        _inc_attempt = _loc["result"].get("attempt_id")\n'
        '    if _inc_gen is None and isinstance(_loc.get("result"), dict):\n'
        '        _inc_gen = _loc["result"].get("generation")\n'
        '    with _records_lock:\n'
        '        record = _records.get(delegation_id)\n'
        '        if record is None:\n'
        '            return\n'
        '        _rec_attempt = record.get("attempt_id")\n'
        '        _rec_gen = record.get("generation")\n'
        '        if _rec_attempt is not None and _inc_attempt is not None and _inc_attempt != _rec_attempt:\n'
        '            return\n'
        '        if _rec_gen is not None and _inc_gen is not None and _inc_gen != _rec_gen:\n'
        '            return\n'
        '        cur_st = record.get("status")\n'
        '        if cur_st not in _ACTIVE_STATES:\n'
        '            if not (cur_st == "stalled" and status not in ("stalled", "timeout")):\n'
        '                return\n'
        '            _has_attempt_match = _rec_attempt is not None and _inc_attempt == _rec_attempt\n'
        '            _has_gen_match = _rec_gen is not None and _inc_gen == _rec_gen\n'
        '            if not (_has_attempt_match or _has_gen_match):\n'
        '                return\n'
        '            if _rec_attempt is not None and _inc_attempt != _rec_attempt:\n'
        '                return\n'
        '            if _rec_gen is not None and _inc_gen != _rec_gen:\n'
        '                return\n'
        '        record["status"] = "finalizing"'
    )
    if MARK in source:
        if '_has_attempt_match' in source:
            return source
        legacy_block = (
            '    # v17r-reliability-v1: allow late real completion to supersede stalled placeholder.\n'
            '    with _records_lock:\n'
            '        record = _records.get(delegation_id)\n'
            '        if record is None:\n'
            '            return\n'
            '        cur_st = record.get("status")\n'
            '        if cur_st not in _ACTIVE_STATES and not (cur_st == "stalled" and status not in ("stalled", "timeout")):\n'
            '            return\n'
            '        record["status"] = "finalizing"'
        )
        if legacy_block in source:
            return source.replace(legacy_block, new, 1)
        raise ValueError(f'partial {MARK} patch in {path}')
    return _replace_once(source, old, new, path)


PATCHERS = {
    'tools/tool_search_catalog.py': _patch_tool_search_catalog,
    'agent/prompt_builder.py': _patch_prompt_builder,
    'agent/conversation_compression.py': _patch_conversation_compression,
    'tools/mcp_tool_agent.py': _patch_mcp_tool_agent,
    'tools/mcp_schema_cache.py': _patch_mcp_schema_cache,
    'tools/tool_result_storage.py': _patch_tool_result_storage,
    'agent/tool_dispatch_helpers.py': _patch_tool_dispatch_helpers,
    'tools/web_result_cache.py': _patch_web_result_cache,
    'tools/web_tools_extract.py': _patch_web_tools_extract,
    'tools/web_tools_truncate.py': _patch_web_tools_truncate,
    'tools/web_tools.py': _patch_web_tools,
    'agent/context_compressor.py': _patch_context_compressor,
    'hermes_state_compression.py': _patch_hermes_state_compression,
    'tools/registry.py': _patch_registry,
    'tools/mcp_tool_discovery.py': _patch_mcp_tool_discovery,
    'gateway/run_notifications.py': _patch_run_notifications,
    'tools/async_delegation.py': _patch_async_delegation,
}


def patch(source: str, path: str) -> str:
    updated = PATCHERS[path](source)
    compile(updated, path, 'exec')
    return updated


def apply_patch(root: Path | str) -> bool:
    root = Path(root)
    updates = []
    for rel in PATCHERS:
        file_path = root / rel
        if not file_path.is_file():
            raise ValueError(f'missing Hermes reliability target: {rel}')
        original = file_path.read_text(encoding='utf-8')
        updated = patch(original, rel)
        updates.append((file_path, original, updated))
    changed = False
    for file_path, original, updated in updates:
        if updated != original:
            file_path.write_text(updated, encoding='utf-8')
            changed = True
    return changed


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('root', type=Path)
    apply_patch(parser.parse_args().root)
