"""Pure capability wording and delegate-result disclosure; no Hermes imports."""
from collections.abc import Mapping
import json


def _label(value, limit=256):
    return ' '.join(value.split())[:limit] if isinstance(value, str) and value.strip() else '未知'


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
