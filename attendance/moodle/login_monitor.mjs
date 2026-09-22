// Moodle login monitor. When the session has been lost for longer than the
// grace period (seen by the full sync or the attendance watcher), write one
// action_required row to attendance_notifications telling the user how to log
// in; mark it resolved once Moodle is reachable again. One open alert at a
// time, also across container restarts (NOT EXISTS on unresolved rows).

const KEY_PREFIX = "moodle_login_required:";

export function loginAlertMessage(downSinceMs) {
  const myt = new Date(downSinceMs + 8 * 3600_000).toISOString().slice(0, 16).replace("T", " ");
  return `Moodle 登录已失效（${myt} MYT 起），签到码和作业同步已暂停。`
    + "请在电脑上运行 ssh -N -L 6080:127.0.0.1:6080 -p 2222 root@23.27.96.243 ，"
    + "然后打开 http://127.0.0.1:6080/vnc.html 在浏览器里重新登录 Monash。登录恢复后此提醒会自动标记为已解决。";
}

// Pure transition. state: { downSince?, downSource?, alerted?, checked? }
export function loginAlertStep(state, { loggedIn, now, graceMs, source = null }) {
  if (loggedIn) {
    const action = state.alerted || !state.checked ? "resolve" : null;
    return { state: { checked: true }, action };
  }
  const downSince = state.downSince ?? now;
  const next = { ...state, checked: true, downSince, downSource: state.downSource ?? source };
  const action = !state.alerted && now - downSince >= graceMs ? "alert" : null;
  return { state: next, action };
}

export function createLoginMonitor({
  pool, graceMs = Number(process.env.MOODLE_LOGIN_ALERT_MINUTES || 3) * 60_000, now = Date.now,
  period = process.env.ATTENDANCE_TEACHING_PERIOD || "S2 2026", log = console.log,
}) {
  let state = {};
  let chain = Promise.resolve();

  async function apply(loggedIn, source) {
    const { state: next, action } = loginAlertStep(state, { loggedIn, now: now(), graceMs, source });
    try {
      if (action === "alert") {
        const downSince = new Date(next.downSince).toISOString();
        const result = await pool.query(
          `INSERT INTO attendance_notifications(dedupe_key,kind,teaching_period,course_code,week,message,payload)
           SELECT $1,'action_required',$2,'MOODLE',NULL,$3,$4::jsonb
           WHERE NOT EXISTS (SELECT 1 FROM attendance_notifications
                             WHERE dedupe_key LIKE '${KEY_PREFIX}%' AND NOT (payload ? 'resolved_at'))
           ON CONFLICT (dedupe_key) DO NOTHING RETURNING id`,
          [`${KEY_PREFIX}${downSince}`, period, loginAlertMessage(next.downSince),
            JSON.stringify({ reason: "moodle_login_required", down_since: downSince, detected_by: next.downSource })],
        );
        log("moodle_login_alert", result.rows.length ? "raised" : "already_open", downSince);
        next.alerted = true;
      } else if (action === "resolve") {
        const result = await pool.query(
          `UPDATE attendance_notifications SET payload = payload || jsonb_build_object('resolved_at', now())
           WHERE dedupe_key LIKE '${KEY_PREFIX}%' AND NOT (payload ? 'resolved_at') RETURNING id`,
        );
        if (result.rows.length) log("moodle_login_alert", "resolved", result.rows.length);
      }
      state = next;
    } catch (error) {
      // Keep the previous state so the same action is retried next time.
      log("moodle_login_alert_failed", String(error.message).slice(0, 200));
      state = { ...next, alerted: state.alerted, checked: state.checked };
    }
  }

  return {
    observe(loggedIn, source) {
      chain = chain.then(() => apply(Boolean(loggedIn), source));
      return chain;
    },
    status() {
      return { loggedIn: state.downSince == null && Boolean(state.checked), downSince: state.downSince ?? null, alerted: Boolean(state.alerted) };
    },
  };
}
