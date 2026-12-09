"""Exact user-only native commands; never natural-language inferred approval."""
import re
import json

STUDENT_COMMANDS = frozenset(('submit_student_deadline', 'read_admin_case', 'create_admin_case',
    'set_admin_phase', 'request_admin_supplement', 'decide_admin_case', 'close_admin_case'))
STUDENT_INPUT_COMMANDS = frozenset(('import_student_ics', 'import_student_manual', 'import_student_document'))
STUDENT_NATIVE_COMMANDS = STUDENT_COMMANDS | STUDENT_INPUT_COMMANDS


def is_student_boundary(text):
    """Batch classification only; neither admission nor permission to execute."""
    return isinstance(text,str) and text.startswith(('student ','/student '))


def parse_command(text):
    if not isinstance(text, str):
        return None
    token = r'([A-Za-z0-9_.:-]{1,128})'
    match = re.fullmatch(r'(?:/student|student) input ics '+token, text)
    if match:
        return 'import_student_ics', dict(input_selector=match[1])
    match = re.fullmatch(r'(?:/student|student) input (manual|document) '+token+' '+token, text)
    if match:
        return 'import_student_'+match[1], dict(school_selector=match[2], selector=match[3])
    match = re.fullmatch(r'(?:/student|student) deadline '+token+' '+token, text)
    if match:
        return 'submit_student_deadline', dict(school_selector=match[1], task_id=match[2])
    match = re.fullmatch(r'(?:/student|student) case read '+token+' '+token, text)
    if match:
        return 'read_admin_case', dict(admin_selector=match[1], case_id=match[2])
    match = re.fullmatch(r'(?:/student|student) case create '+token+r' (.{1,4000})', text)
    if match:
        try:
            def unique(pairs):
                result = {}
                for k, v in pairs:
                    if k in result: raise ValueError('duplicate command field')
                    result[k] = v
                return result
            intent = json.loads(match[2], object_pairs_hook=unique)
            if (not isinstance(intent, dict) or set(intent) != {'kind', 'subject'} or
                    not all(isinstance(v, str) and 0 < len(v.strip()) <= 500 for v in intent.values())):
                return None
            return 'create_admin_case', dict(intent, admin_selector=match[1])
        except (ValueError, TypeError):
            return None
    match = re.fullmatch(r'(?:/student|student) admin (set_admin_phase|request_admin_supplement|decide_admin_case|close_admin_case) '+token+r' (.{1,8000})', text)
    if match:
        try:
            from assisthub_core import contracts as c
            def unique(pairs):
                result = {}
                for k, v in pairs:
                    if k in result: raise ValueError('duplicate command field')
                    result[k] = v
                return result
            args = json.loads(match[3], object_pairs_hook=unique)
            if not isinstance(args, dict) or 'admin_selector' in args: return None
            c._json_structure(args, reject_authority=True)
            return match[1], dict(args, admin_selector=match[2])
        except (ValueError, TypeError):
            return None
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
