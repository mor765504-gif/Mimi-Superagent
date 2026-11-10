"""Profile-scoped native read tools backed by the owned Core P6 authority."""


def register(ctx):
    from pathlib import Path
    from hermes_constants import get_hermes_home
    from tools import skills_tool
    from deploy.mimi_cli.mimi_skill_features import native_read, refresh_bound, guard_skill_write
    home = Path(get_hermes_home()).resolve()

    def read(operation, args, **kwargs):
        if Path(get_hermes_home()).resolve() != home:
            import json
            return json.dumps({'success': False, 'error': 'managed_skill_profile_mismatch'})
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
        if tool_name == 'skill_manage':
            return guard_skill_write(home, skills_tool, args or {})
        return None

    def pre_llm_call(**kwargs):
        refresh_bound(home)

    ctx.register_hook('pre_tool_call', pre_tool_call)
    ctx.register_hook('pre_llm_call', pre_llm_call)
