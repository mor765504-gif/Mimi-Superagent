"""Profile-scoped native read tools backed by the owned Core P6 authority."""


def register(ctx):
    from pathlib import Path
    from hermes_constants import get_hermes_home
    from tools import skills_tool
    from deploy.mimi_cli.mimi_skill_features import (
        native_read, refresh_bound, guard_skill_write, is_skill_disabled,
    )
    home = Path(get_hermes_home()).resolve()

    def read(operation, args, **kwargs):
        if Path(get_hermes_home()).resolve() != home:
            import json
            return json.dumps({'success': False, 'error': 'managed_skill_profile_mismatch'})
        if operation == 'view' and is_skill_disabled((args or {}).get('name')):
            import json
            return json.dumps({'success': False, 'error': 'skill_disabled'})
        return native_read(home, skills_tool, operation, args, **kwargs)

    # Native PluginContext enforces allow_tool_override and owns overlay teardown.
    # Direct skills_tool functions remain unchanged for P6's pending artifact probe.
    ctx.register_tool(name='skills_list', toolset='skills', schema=skills_tool.SKILLS_LIST_SCHEMA,
        handler=lambda args, **kwargs: read('list', args, **kwargs),
        check_fn=skills_tool.check_skills_requirements, override=True)
    ctx.register_tool(name='skill_view', toolset='skills', schema=skills_tool.SKILL_VIEW_SCHEMA,
        handler=lambda args, **kwargs: read('view', args, **kwargs),
        check_fn=skills_tool.check_skills_requirements, override=True)

    def pre_tool_call(tool_name=None, args=None, **kwargs):
        payload = args or {}
        if tool_name in ('skill_view', 'skill_execute') and is_skill_disabled(payload.get('name')):
            return {'action': 'block', 'message': 'Skill is disabled.'}
        if tool_name == 'skill_manage':
            if is_skill_disabled(payload.get('name')):
                return {'action': 'block', 'message': 'Skill is disabled.'}
            return guard_skill_write(home, skills_tool, payload)
        return None

    def pre_llm_call(**kwargs):
        refresh_bound(home)

    ctx.register_hook('pre_tool_call', pre_tool_call)
    ctx.register_hook('pre_llm_call', pre_llm_call)
