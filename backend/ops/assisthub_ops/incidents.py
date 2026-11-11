"""Incident state machine (pure). One open incident per component.

plan_incident(current, open_incident, parent_has_open_incident, policy, now) -> actions:
  ('open',    {severity, reason_code, notify, user_action})
  ('update',  {severity, reason_code, notify, user_action})   severity or reason changed
  ('touch',   {})                                              still open, nothing new
  ('resolve', {notify})
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import List, Optional, Tuple

SEVERITY_RANK = {'warning': 1, 'critical': 2}
MYT = timezone(timedelta(hours=8))


@dataclass
class Policy:
    fail_after_s: int = 120
    degrade_after_s: int = 900
    unknown_after_s: int = 300
    recover_after_s: int = 120

    @classmethod
    def from_expectations(cls, expectations: Optional[dict]) -> 'Policy':
        e = expectations or {}
        return cls(**{k: int(e[k]) for k in ('fail_after_s', 'degrade_after_s', 'unknown_after_s', 'recover_after_s') if k in e})


def next_since(previous: Optional[dict], health: str, now: datetime) -> Tuple[datetime, bool]:
    """Keep a same-health streak only while the previous observation covers now.

    The expiry view uses valid_until < now, so equality still provides coverage.
    Missing validity cannot establish continuity. A gap alone is not a health transition.
    """
    same_health = previous is not None and previous.get('health') == health
    if same_health:
        since = previous.get('since')
        observed_at = previous.get('observed_at')
        valid_until = previous.get('valid_until')
        if since and observed_at and valid_until and since <= observed_at <= now <= valid_until:
            return since, False
    return now, not same_health


def _wanted(current: dict, policy: Policy, now_age: float) -> Optional[str]:
    health = current['health']
    if health == 'failed' and now_age >= policy.fail_after_s:
        return 'critical'
    if health == 'degraded' and now_age >= policy.degrade_after_s:
        return 'warning'
    if health == 'unknown' and now_age >= policy.unknown_after_s:
        return 'warning'
    return None


def plan_incident(current: dict, open_incident: Optional[dict], parent_has_open_incident: bool,
                  policy: Policy, now: datetime) -> List[tuple]:
    streak = max(0.0, (now - current['since']).total_seconds())
    health = current['health']
    ok = health in ('healthy', 'not_applicable')

    if open_incident is None:
        severity = None if ok else _wanted(current, policy, streak)
        if not severity:
            return []
        return [('open', {'severity': severity, 'reason_code': current['reason_code'],
                          'notify': not parent_has_open_incident, 'user_action': bool(current.get('user_action'))})]

    if ok:
        if streak >= policy.recover_after_s:
            return [('resolve', {'notify': bool(open_incident.get('notified'))})]
        return [('touch', {})]

    severity = _wanted(current, policy, streak)
    if severity is None:
        return [('touch', {})]
    if open_incident.get('inhibited') and not parent_has_open_incident:
        return [('update', {'severity': max((severity, open_incident['severity']), key=SEVERITY_RANK.get),
                            'reason_code': current['reason_code'], 'notify': True,
                            'user_action': bool(current.get('user_action'))})]
    escalated = SEVERITY_RANK[severity] > SEVERITY_RANK.get(open_incident['severity'], 0)
    if escalated:
        return [('update', {'severity': severity, 'reason_code': current['reason_code'],
                            'notify': not parent_has_open_incident, 'user_action': bool(current.get('user_action'))})]
    if SEVERITY_RANK[severity] == SEVERITY_RANK.get(open_incident['severity']) and current['reason_code'] != open_incident['reason_code']:
        return [('update', {'severity': open_incident['severity'], 'reason_code': current['reason_code'],
                            'notify': False, 'user_action': bool(current.get('user_action'))})]
    return [('touch', {})]


def _myt(at: datetime) -> str:
    return at.astimezone(MYT).strftime('%m-%d %H:%M MYT')


def format_open(component_name: str, incident: dict) -> str:
    icon = '🔴' if incident['severity'] == 'critical' else '🟠'
    lines = [f"{icon} AssistHub · {component_name}",
             f"{incident['reason_code']}: {incident.get('summary') or ''}".strip(),
             f"开始于 {_myt(incident['opened_at'])}"]
    if incident.get('user_action'):
        lines.insert(1, '需要你处理')
    return '\n'.join(lines)[:590]


def format_resolve(component_name: str, incident: dict, now: datetime) -> str:
    minutes = int((now - incident['opened_at']).total_seconds() // 60)
    return f"✅ AssistHub · {component_name} 已恢复\n原因 {incident['reason_code']}，持续 {minutes} 分钟"
