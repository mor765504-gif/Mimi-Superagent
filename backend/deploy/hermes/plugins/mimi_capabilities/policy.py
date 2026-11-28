"""Pure capability wording and delegate-result disclosure; no Hermes imports."""
from collections.abc import Mapping, Sequence
import json
import re

_SECRET_SCRUB_PATTERNS = (
    re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=-]{8,}", re.IGNORECASE),
    re.compile(
        r"\b(password|passwd|pwd|secret|otp|totp|passcode|access_token|refresh_token|"
        r"id_token|session_token|api_key|apikey|client_secret|private_key)\s*([:=])\s*([^\s&\"',;]+)",
        re.IGNORECASE,
    ),
    re.compile(r"\b(sk-[A-Za-z0-9_-]{12,}|gh[pousr]_[A-Za-z0-9]{12,}|xox[baprs]-[A-Za-z0-9-]{10,})\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
)


def _scrub_secret_text(value: str) -> str:
    out = value
    out = _SECRET_SCRUB_PATTERNS[0].sub("Bearer [REDACTED]", out)
    out = _SECRET_SCRUB_PATTERNS[1].sub(r"\1\2[REDACTED]", out)
    out = _SECRET_SCRUB_PATTERNS[2].sub("[REDACTED]", out)
    out = _SECRET_SCRUB_PATTERNS[3].sub("[REDACTED_JWT]", out)
    return out


def _label(value, limit=256):
    if not isinstance(value, str) or not value.strip():
        return '未知'
    return ' '.join(_scrub_secret_text(value).split())[:limit]


def summarize_plugin_chat_tools(
    projection: Mapping | None,
    *,
    max_tools: int | None = None,
    max_uncallable: int | None = None,
) -> dict:
    """Build a bounded, secret-free `plugins_summary` dict from `PluginChatToolBridge.list_callable_tools()`."""
    if not isinstance(projection, Mapping):
        return {
            'ready_ids': [],
            'callable_tools': [],
            'callable_tool_count': 0,
            'uncallable': [],
        }

    raw_tools = projection.get('tools')
    tool_items = raw_tools if isinstance(raw_tools, Sequence) and not isinstance(raw_tools, (str, bytes)) else ()
    ready_ids: list[str] = []
    callable_tools: list[dict] = []
    safe_max_tools = max(1, int(max_tools)) if max_tools is not None else None

    for item in tool_items:
        if not isinstance(item, Mapping):
            continue
        pid = item.get('plugin_id')
        tool_key = item.get('tool_key')
        raw_tool = item.get('raw_tool_name')
        if not isinstance(pid, str) or not pid.strip() or not isinstance(raw_tool, str) or not raw_tool.strip():
            continue
        clean_pid = _label(pid, limit=128)
        if clean_pid not in ready_ids:
            ready_ids.append(clean_pid)
        if safe_max_tools is None or len(callable_tools) < safe_max_tools:
            callable_tools.append({
                'tool_key': _label(tool_key, limit=256) if isinstance(tool_key, str) and tool_key.strip() else _label(raw_tool, limit=128),
                'plugin_id': clean_pid,
                'raw_provider_id': _label(item.get('raw_provider_id'), limit=128),
                'raw_server_id': _label(item.get('raw_server_id'), limit=128),
                'raw_tool_name': _label(raw_tool, limit=128),
                'runtime_kind': _label(item.get('runtime_kind'), limit=64),
                'description': _label(item.get('description'), limit=160) if isinstance(item.get('description'), str) and item.get('description').strip() else '',
            })

    raw_uncallable = projection.get('uncallable_summary')
    uncallable_items = (
        raw_uncallable
        if isinstance(raw_uncallable, Sequence) and not isinstance(raw_uncallable, (str, bytes))
        else ()
    )
    uncallable: list[dict] = []
    safe_max_uncallable = max(1, int(max_uncallable)) if max_uncallable is not None else None
    for item in uncallable_items:
        if not isinstance(item, Mapping):
            continue
        pid = item.get('plugin_id')
        if not isinstance(pid, str) or not pid.strip():
            continue
        if safe_max_uncallable is None or len(uncallable) < safe_max_uncallable:
            entry = {
                'plugin_id': _label(pid, limit=128),
                'runtime_state': _label(item.get('runtime_state'), limit=64),
                'reason': _label(item.get('reason'), limit=64),
            }
            err_code = item.get('error_code')
            if not isinstance(err_code, str) or not err_code.strip():
                last_err = item.get('last_error')
                if isinstance(last_err, Mapping):
                    err_code = last_err.get('code')
            if isinstance(err_code, str) and err_code.strip():
                entry['error_code'] = _label(err_code, limit=64)
            uncallable.append(entry)

    ready_ids.sort()
    return {
        'ready_ids': ready_ids,
        'callable_tools': callable_tools,
        'callable_tool_count': len(callable_tools),
        'uncallable': uncallable,
    }


def project_plugin_bridge_summary(
    bridge,
    identity,
    *,
    session_id: str | None = None,
    run_id: str | None = None,
    max_tools: int | None = None,
    max_uncallable: int | None = None,
) -> dict:
    """Fail-closed helper to project `PluginChatToolBridge` callable tools into `plugins_summary`.

    When the bridge raises an error (e.g. stale generation, auth required, transport error),
    surfaces explicit unavailable/error markers instead of collapsing to an empty catalog.
    """
    if bridge is None or not hasattr(bridge, 'list_callable_tools'):
        return summarize_plugin_chat_tools(None)
    try:
        projection = bridge.list_callable_tools(identity, session_id=session_id, run_id=run_id)
    except Exception as exc:
        raw_code = getattr(exc, 'code', None)
        error_code = (
            _label(raw_code, limit=64)
            if isinstance(raw_code, str) and raw_code.strip()
            else 'BRIDGE_UNAVAILABLE'
        )
        summary = summarize_plugin_chat_tools(None)
        summary['bridge_status'] = 'unavailable'
        summary['error_code'] = error_code
        return summary
    return summarize_plugin_chat_tools(
        projection,
        max_tools=max_tools,
        max_uncallable=max_uncallable,
    )


def format_plugin_tools_statement(
    plugins_summary: Mapping | None,
    *,
    max_tools: int | None = None,
    max_chars: int = 3200,
) -> str:
    """Format bounded, truthful disclosure lines for ready plugin tools and uncallable plugins."""
    if not isinstance(plugins_summary, Mapping):
        return ''
    if plugins_summary.get('bridge_status') == 'unavailable' or plugins_summary.get('error_code'):
        err_code = _label(plugins_summary.get('error_code') or 'BRIDGE_UNAVAILABLE', limit=64)
        return f'插件网关当前状态不可用（{err_code}），无法确认已就绪插件目录，不可将其视为空目录。'
    ready = plugins_summary.get('ready_ids') or ()
    ready_text = ', '.join(_label(x, limit=96) for x in ready) if ready else '无'
    lines = [f'插件网关当前已就绪插件：{ready_text}（安装与启用均须经宿主显式授权与健康探测）。']

    callable_tools = plugins_summary.get('callable_tools')
    if isinstance(callable_tools, Sequence) and not isinstance(callable_tools, (str, bytes)) and callable_tools:
        selected = callable_tools[:max(1, int(max_tools))] if max_tools is not None else callable_tools
        tool_labels: list[str] = []
        compact_groups: dict[str, list[str]] = {}
        for tool in selected:
            if isinstance(tool, Mapping):
                key = tool.get('tool_key') or tool.get('raw_tool_name')
                if isinstance(key, str) and key.strip():
                    tool_labels.append(_label(key, limit=128))
                pid = _label(tool.get('plugin_id'), limit=64)
                raw_name = tool.get('raw_tool_name') or key
                if isinstance(raw_name, str) and raw_name.strip():
                    compact_groups.setdefault(pid, []).append(_label(raw_name, limit=64))
            elif isinstance(tool, str) and tool.strip():
                lbl = _label(tool, limit=128)
                tool_labels.append(lbl)
                compact_groups.setdefault('_', []).append(lbl)
        if tool_labels:
            full_line = f"当前可调用插件工具：{', '.join(tool_labels)}（仅限当前会话有效授权与探测就绪状态）。"
            budget = max(256, int(max_chars))
            if len('\n'.join(lines)) + 1 + len(full_line) <= budget:
                lines.append(full_line)
            else:
                # Compact grouped representation preserves full active tool inventory within budget.
                grouped_parts = [
                    f"{pid}[{','.join(names)}]" if pid != '_' else ','.join(names)
                    for pid, names in compact_groups.items()
                ]
                compact_line = f"当前可调用插件工具（共{len(tool_labels)}个）：{'; '.join(grouped_parts)}（仅限当前会话有效授权与探测就绪状态）。"
                lines.append(compact_line)

    uncallable = plugins_summary.get('uncallable')
    if isinstance(uncallable, Sequence) and not isinstance(uncallable, (str, bytes)) and uncallable:
        blocked_labels: list[str] = []
        for entry in uncallable:
            if isinstance(entry, Mapping):
                pid = entry.get('plugin_id')
                reason = entry.get('reason') or entry.get('runtime_state')
                err_code = entry.get('error_code')
                if isinstance(pid, str) and pid.strip():
                    detail = _label(reason, limit=48)
                    if isinstance(err_code, str) and err_code.strip():
                        detail = f"{detail}:{_label(err_code, limit=48)}"
                    blocked_labels.append(f"{_label(pid, limit=96)}({detail})")
        if blocked_labels:
            lines.append(f"未就绪或未授权插件（当前不可调用）：{', '.join(blocked_labels)}。")

    return '\n'.join(lines)


def capability_statement(availability: Mapping, session: Mapping) -> str:
    """Describe the host's capabilities without routing individual user turns."""
    model = availability.get('delegate_model')
    delegate = availability.get('delegate_task') is True and isinstance(model, str) and bool(model.strip())
    lines = [f"当前窗口：provider={_label(session.get('provider'))}；model={_label(session.get('model'))}。",
             '只在用户允许的 provider、预算、数据区域与权限范围内选择能力。',
             '用户指定当前模型时不委派；例如明确要求当前窗口的 DeepSeek，应由当前模型完成。',
             'Opus 不可用时如实说明，不以当前模型或其他模型冒充。']
    if delegate:
        lines += [f'可以调用 delegate_task；宿主配置的研究助手模型为 {_label(model)}。',
                  '按任务语义判断是否委派：需要多来源检索、文献综述或研究设计等深度研究，'
                  '或用户明确要求研究助手时可委派；日常聊天、读书学习与进度查询由当前窗口处理。']
        if availability.get('delegate_fallback_silent') is True:
            lines.append('宿主配置存在切换到其他 provider 或模型的回落路径；配置模型不保证是实际完成模型，'
                         '须依据委派结果说明实际模型，不得冒充用户指定模型。')
    else:
        lines.append('研究助手当前不可用（工具不可用或委派模型未明确配置）。')
    if availability.get('research_export') is True:
        lines.append('已有结果的导出或发送使用 research_export；用户说“用 opus/claude”但目的只是'
                     '导出或发送已有结果时，不重新研究，不为导出重新委派。')
    else:
        lines.append('已有结果的导出或发送能力当前不可用；不重新研究，不为导出重新委派。')
    lines.append('公开检索可使用 web_search。' if availability.get('web_search') is True
                 else '公开检索能力当前不可用。')
    lines.append('已注册的 scholar-raw 学术库工具可用。' if availability.get('scholar_raw') is True
                 else '学术库能力当前不可用。')
    plugins_summary = availability.get('plugins_summary')
    if isinstance(plugins_summary, Mapping):
        plugin_block = format_plugin_tools_statement(plugins_summary)
        if plugin_block:
            lines.append(plugin_block)
    return '\n'.join(lines)


def delegation_fallback_is_silent(delegation_cfg: Mapping) -> bool:
    """Whether an explicit fallback changes the primary provider/model pair."""
    primary = (delegation_cfg.get('provider'), delegation_cfg.get('model'))
    fallbacks = delegation_cfg.get('fallback_providers')
    if not isinstance(fallbacks, (list, tuple)):
        return False
    return any(isinstance(item, Mapping) and
               (item.get('provider', primary[0]), item.get('model', primary[1])) != primary
               for item in fallbacks)


def annotate_delegate_result(result: str, expected_model: str | None) -> str | None:
    """Append actual-model disclosure, preserving the complete original result."""
    if not isinstance(result, str) or not isinstance(expected_model, str) or not expected_model.strip():
        return None
    try:
        payload = json.loads(result)
    except (ValueError, RecursionError):
        return None
    entries = payload.get('results', [payload]) if isinstance(payload, dict) else payload
    if not isinstance(entries, list):
        return None
    models = []
    for entry in entries:
        model = entry.get('model') if isinstance(entry, dict) else None
        if isinstance(model, str) and model.strip() and model != expected_model and model not in models:
            models.append(model)
    if not models:
        return None
    return result + '\n' + '\n'.join(
        f'本次实际由 {_label(model)} 完成，不是 {_label(expected_model)}。' for model in models)
