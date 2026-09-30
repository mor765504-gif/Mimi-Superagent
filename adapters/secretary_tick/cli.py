"""`python -m adapters.secretary_tick`: one upkeep pass over the Core socket.

Three named commands, in order, all idempotent:
  sync_source_tasks   Moodle assignments that are not submitted become tasks
  sync_source_events  verified attendance codes become class commitments
  sync_timetable      the weekly pattern in past codes becomes the coming weeks' classes
                      (only the user's own groups, read from get_attendance)
  sync_email_items    deadlines and events read from university mail (the mail watcher
                      also runs it right after reading; this is the periodic catch-up)
  plan_schedule       assign movable work to dates using declared daily capacity

It writes nothing itself and decides nothing: Core owns both. A Core that cannot be
reached is exit 2, and the next tick simply tries again.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from assisthub_core.core_protocol import CoreClient, CoreError, CoreUnavailable


def run_tick(core, horizon_days=None):
    synced = core.tool("sync_source_tasks")
    if synced["status"] == "unavailable":
        return {"sync": "unavailable", "error": synced["error"]}
    classes = core.tool("sync_source_events")
    if classes["status"] == "unavailable":
        return {"sync": synced["data"], "classes": "unavailable", "error": classes["error"]}
    # the user's own groups live in the legacy attendance view; without them Core
    # refuses to project a timetable rather than projecting the whole cohort's
    attendance = core.tool("get_attendance")
    my_classes = [c for c in ((attendance.get("data") or {}).get("courses") or []) if c.get("my_class")]
    timetable = core.tool("sync_timetable", {"my_classes": my_classes})
    if timetable["status"] == "unavailable":
        return {"sync": synced["data"], "classes": classes["data"], "timetable": "unavailable",
                "error": timetable["error"]}
    mail = core.tool("sync_email_items")  # a failure here must not stop planning
    # internal subscription reminders become FIXED tasks before planning; best effort
    from adapters.subscriptions.reminder import project_due_reminders
    subscriptions = project_due_reminders(core)
    # close what the user already delivered by mail before planning around it; best effort
    reconciled = core.tool("reconcile_mail")
    args = {"horizon_days": horizon_days} if horizon_days else {}
    planned = core.tool("plan_schedule", args)
    if planned["status"] == "unavailable":
        return {"sync": synced["data"], "plan": "unavailable", "error": planned["error"]}
    plan = planned["data"]
    return {"sync": {k: synced["data"][k] for k in ("created", "rescheduled", "completed", "unchanged")},
            "classes": {k: classes["data"][k] for k in ("created", "unchanged")},
            "timetable": {k: timetable["data"][k] for k in ("created", "unchanged", "patterns")},
            "mail": ({k: v for k, v in mail["data"].items() if isinstance(v, int) and not isinstance(v, bool)}
                     if mail["status"] != "unavailable" else "unavailable"),
            "subscriptions": subscriptions,
            "reconcile": ({k: len((reconciled.get("data") or {}).get(k) or [])
                           for k in ("completed", "received", "skipped", "maybe")}
                          if reconciled.get("status") == "ok" else "unavailable"),
            "plan": {"day_plans_made": plan["day_plans_made"], "superseded_blocks": plan["superseded_blocks"],
                     "superseded_day_plans": plan["superseded_day_plans"],
                     "changed_locked_days": plan["changed_locked_days"],
                     "unplaced": [{"title": u["title"], "missing_minutes": u["missing_minutes"]}
                                  for u in plan["unplaced"]]}}


def main(argv=None, env=None, core=None):
    env = os.environ if env is None else env
    parser = argparse.ArgumentParser(prog="python -m adapters.secretary_tick")
    parser.add_argument("--horizon-days", type=int, default=None)
    args = parser.parse_args(argv)
    if core is None:
        socket_path = env.get("ASSISTHUB_CORE_SOCKET")
        if not socket_path:
            print("ASSISTHUB_CORE_SOCKET is not set", file=sys.stderr)
            return 2
        core = CoreClient(socket_path)
    try:
        summary = run_tick(core, args.horizon_days)
    except (CoreUnavailable, CoreError) as exc:
        print("core: %s" % type(exc).__name__, file=sys.stderr)
        return 2
    print(json.dumps(summary, ensure_ascii=False))
    return 2 if "error" in summary else 0
