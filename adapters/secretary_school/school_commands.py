"""Exact user-only native commands; never natural-language inferred approval."""
import re


def parse_command(text):
    patterns=(('draft_school_skill',r'生成技能候选：([a-f0-9]{32}) (.{1,2000})'),
              ('stage_school_skill',r'准备发布技能：([a-z0-9][a-z0-9_-]{0,63}) ([1-9][0-9]{0,5}) ([a-z0-9][a-z0-9_,-]{0,200})'),
              ('confirm_school_release',r'确认发布：([a-f0-9-]{1,64}) (sha256:[a-f0-9]{64})'))
    for name,pattern in patterns:
        match=re.fullmatch(pattern,text)
        if not match:continue
        values=match.groups()
        if name=='draft_school_skill':return name,dict(enrollment_id=values[0],instruction=values[1])
        if name=='stage_school_skill':return name,dict(skill=values[0],version=int(values[1]),profiles=values[2].split(','))
        return name,dict(action_id=values[0],binding_hash=values[1])
    return None
