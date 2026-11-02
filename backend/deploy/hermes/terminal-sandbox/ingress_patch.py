"""Scoped default_ingress capability injection; preserves live P34/stop code."""
import re

HELPER = '''# mts-1-default-terminal-context

def _terminal_sandbox_context():
    try:
        from hermes_cli.config import load_config_readonly
        from hermes_constants import get_hermes_home
        home = get_hermes_home()
        if str(home) != '/home/hermes/.hermes': return ''
        if load_config_readonly().get('terminal', {}).get('backend') != 'mimi_sandbox': return ''
        return (home / 'terminal-sandbox-capability.md').read_text(encoding='utf-8')
    except Exception: return ''


'''

def patch(source):
    if '# mts-1-default-terminal-context' in source:
        if HELPER not in source or 'sandbox_context = _terminal_sandbox_context()' not in source:
            raise ValueError('partial ingress patch')
        return source
    start = source.index('def pre_llm_call(user_message=None,**kwargs):')
    end = source.index('def pre_tool_call(', start)
    block = source[start:end]
    profile = "        if session_value('HERMES_SESSION_PROFILE')!='default':return None"
    if block.count(profile) != 1 or block.count('    return None') != 1:
        raise ValueError('unknown ingress pre_llm structure')
    block = block.replace('    try:', "    sandbox_context = ''\n    try:", 1)
    block = block.replace(profile, profile + '\n        sandbox_context = _terminal_sandbox_context()')
    block, count = re.subn(r"except Exception:return \{'context':('[^']*')\}",
                          r"except Exception:return {'context':\1 + sandbox_context}", block)
    if count != 1: raise ValueError('unknown ingress failure message')
    block = block.replace('    return None', "    return {'context': sandbox_context} if sandbox_context else None")
    return source[:start] + HELPER + block + source[end:]
