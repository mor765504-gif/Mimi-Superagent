#!/usr/bin/env bash
# Read-only verification of the AGY Remote Workbench environment.
# Tri-state results: PASS | FAIL | UNKNOWN.
# If ANY mandatory check fails or is unknown, overall exit code is non-zero.
set -u

sec() { printf '\n===== %s =====\n' "$*"; }

U="${TARGET_USER:-assisthub-agy}"
H="${TARGET_HOME:-/var/lib/assisthub-agy}"
P_INF="${PROXY_INFER:-http://127.0.0.1:18082}"
P_REM="${PROXY_REMOTE:-http://127.0.0.1:18083}"
W="${WORKSPACE_DIR:-$H/workspaces/assisthub}"
UNIT="${REMOTE_UNIT:-antigravity-cli-daemon.service}"
PROC_BASE="${PROC_BASE:-/proc}"

PASS_COUNT=0
FAIL_COUNT=0
UNKNOWN_COUNT=0
declare -a RESULTS=()

record() {
  local id="$1"
  local status="$2" # PASS | FAIL | UNKNOWN
  local desc="$3"
  local evidence="${4:-}"

  case "$status" in
    PASS) PASS_COUNT=$((PASS_COUNT + 1)) ;;
    FAIL) FAIL_COUNT=$((FAIL_COUNT + 1)) ;;
    UNKNOWN) UNKNOWN_COUNT=$((UNKNOWN_COUNT + 1)) ;;
    *) status="UNKNOWN"; UNKNOWN_COUNT=$((UNKNOWN_COUNT + 1)) ;;
  esac

  echo "[$status] $id: $desc"
  if [ -n "$evidence" ]; then
    printf '         evidence: %s\n' "$evidence"
  fi
  RESULTS+=("[$status] $id: $desc")
}

record_info() {
  local id="$1"
  local desc="$2"
  local evidence="${3:-}"

  echo "[INFO] $id: $desc"
  if [ -n "$evidence" ]; then
    printf '         evidence: %s\n' "$evidence"
  fi
  RESULTS+=("[INFO] $id: $desc")
}

# Resolve target UID
if id -u "$U" >/dev/null 2>&1; then
  UID_AGY=$(id -u "$U")
else
  record "0.1_USER_EXIST" "FAIL" "User $U does not exist on this host" "id $U failed"
  UID_AGY=""
fi

as_agy() {
  local rt="/run/user/${UID_AGY:-0}"
  runuser -u "$U" -- env -i USER="$U" LOGNAME="$U" HOME="$H" \
    PATH="$H/.local/bin:/usr/local/bin:/usr/bin:/bin" \
    XDG_RUNTIME_DIR="$rt" \
    DBUS_SESSION_BUS_ADDRESS="unix:path=$rt/bus" \
    AGY_CLI_DISABLE_AUTO_UPDATE=true \
    HTTPS_PROXY="$P_REM" https_proxy="$P_REM" \
    HTTP_PROXY="$P_REM" http_proxy="$P_REM" \
    ALL_PROXY="$P_REM" all_proxy="$P_REM" \
    NO_PROXY="localhost,127.0.0.1,::1" no_proxy="localhost,127.0.0.1,::1" "$@"
}

sec "1. Network Egress & Proxies"
# 1.1 Direct egress (expected HK)
DIRECT_OUT=$(curl -s --max-time 15 https://ipinfo.io/country 2>&1)
DIRECT_EC=$?
if [ $DIRECT_EC -eq 0 ] && [ "$DIRECT_OUT" = "HK" ]; then
  record "1.1_EGRESS_DIRECT" "PASS" "Direct egress is HK" "country=$DIRECT_OUT (exit=$DIRECT_EC)"
elif [ $DIRECT_EC -eq 0 ]; then
  record "1.1_EGRESS_DIRECT" "FAIL" "Direct egress is not HK" "country=$DIRECT_OUT (exit=$DIRECT_EC)"
else
  record "1.1_EGRESS_DIRECT" "UNKNOWN" "Direct egress probe failed or timed out" "error=$DIRECT_OUT (exit=$DIRECT_EC)"
fi

# 1.2 18082 inference egress (expected KR)
INF_OUT=$(curl -s --max-time 15 -x "$P_INF" https://ipinfo.io/country 2>&1)
INF_EC=$?
if [ $INF_EC -eq 0 ] && [ "$INF_OUT" = "KR" ]; then
  record "1.2_EGRESS_18082" "PASS" "18082 inference proxy egress is KR" "country=$INF_OUT (exit=$INF_EC)"
elif [ $INF_EC -eq 0 ]; then
  record "1.2_EGRESS_18082" "FAIL" "18082 inference proxy egress is not KR" "country=$INF_OUT (exit=$INF_EC)"
else
  record "1.2_EGRESS_18082" "FAIL" "18082 inference proxy egress unreachable" "error=$INF_OUT (exit=$INF_EC)"
fi

# 1.3 18083 remote-control egress (expected KR)
REM_OUT=$(curl -s --max-time 15 -x "$P_REM" https://ipinfo.io/country 2>&1)
REM_EC=$?
if [ $REM_EC -eq 0 ] && [ "$REM_OUT" = "KR" ]; then
  record "1.3_EGRESS_18083" "PASS" "18083 remote-control proxy egress is KR" "country=$REM_OUT (exit=$REM_EC)"
elif [ $REM_EC -eq 0 ]; then
  record "1.3_EGRESS_18083" "FAIL" "18083 remote-control proxy egress is not KR" "country=$REM_OUT (exit=$REM_EC)"
else
  record "1.3_EGRESS_18083" "FAIL" "18083 remote-control proxy egress unreachable" "error=$REM_OUT (exit=$REM_EC)"
fi

# 1.4 Proxy loopback binding check (18082 and 18083 must be strictly loopback, no 0.0.0.0 or ::)
PUB_PROXY_RAW=$(ss -tulpn 2>&1)
PUB_PROXY_EC=$?
if [ $PUB_PROXY_EC -ne 0 ]; then
  record "1.4_PROXY_BINDING" "UNKNOWN" "ss command failed (exit=$PUB_PROXY_EC): $PUB_PROXY_RAW"
else
  PUB_PROXY=$(echo "$PUB_PROXY_RAW" | awk '$5 ~ /:(18082|18083)$/ && ($5 ~ /^(0\.0\.0\.0:|\[::\]:|\*:)/ || $5 !~ /^(127\.|\[::1\])/) { print $0 }' || true)
  if [ -n "$PUB_PROXY" ]; then
    record "1.4_PROXY_BINDING" "FAIL" "Proxy ports 18082/18083 are listening on public/non-loopback interfaces" "$PUB_PROXY"
  else
    LISTEN_18082=$(ss -ltn 'sport = :18082' -H 2>/dev/null | grep -E '127\.0\.0\.1|::1' || true)
    LISTEN_18083=$(ss -ltn 'sport = :18083' -H 2>/dev/null | grep -E '127\.0\.0\.1|::1' || true)
    if [ -n "$LISTEN_18082" ] && [ -n "$LISTEN_18083" ]; then
      record "1.4_PROXY_BINDING" "PASS" "Proxy ports 18082 and 18083 strictly bound to loopback" "18082=$LISTEN_18082, 18083=$LISTEN_18083"
    else
      record "1.4_PROXY_BINDING" "FAIL" "Proxy ports 18082 or 18083 not listening on loopback" "18082=$LISTEN_18082, 18083=$LISTEN_18083"
    fi
  fi
fi

sec "2. Inference Gateway Health"
SOCK="/run/assisthub-agy/agy.sock"
if [ -S "$SOCK" ]; then
  SOCK_LS=$(ls -l "$SOCK")
  SOCK_GRP=$(stat -c '%G' "$SOCK" 2>/dev/null || stat -f '%Sg' "$SOCK" 2>/dev/null || echo "unknown")
  record "2.1_INFER_SOCK" "PASS" "Inference socket is present" "$SOCK_LS (group=$SOCK_GRP)"
else
  record "2.1_INFER_SOCK" "FAIL" "Inference socket $SOCK not found" "missing socket"
fi

sec "3. Remote Control Daemon State & Identity"
# 3.1 Unit discovery & active state
UNIT_ACTIVE=$(as_agy systemctl --user is-active "$UNIT" 2>/dev/null || true)
if [ "$UNIT_ACTIVE" = "active" ]; then
  record "3.1_DAEMON_UNIT" "PASS" "Remote Control systemd user unit $UNIT is active" "state=$UNIT_ACTIVE"
else
  BG_PID=$(pgrep -u "$U" -f "remote-control.*serve" 2>/dev/null | head -1 || true)
  if [ -n "$BG_PID" ]; then
    record "3.1_DAEMON_UNIT" "FAIL" "Remote Control systemd unit $UNIT not active (fallback pid=$BG_PID running)" "unit_state=$UNIT_ACTIVE"
  else
    record "3.1_DAEMON_UNIT" "FAIL" "Remote Control daemon is not running" "unit_state=$UNIT_ACTIVE"
  fi
fi

# 3.2 Daemon PID, UID and non-root execution
DAEMON_PID=$(as_agy systemctl --user show "$UNIT" -p MainPID --value 2>/dev/null || true)
if [ -z "$DAEMON_PID" ] || [ "$DAEMON_PID" = "0" ]; then
  DAEMON_PID=$(pgrep -u "$U" -f "remote-control.*serve" 2>/dev/null | head -1 || true)
fi

ROOT_PROC=$(pgrep -u 0 -f "remote-control.*serve" 2>/dev/null || true)
if [ -n "$ROOT_PROC" ]; then
  record "3.2_ROOT_EXEC" "FAIL" "Remote Control process running as ROOT (UID 0)" "root_pids=$ROOT_PROC"
else
  record "3.2_ROOT_EXEC" "PASS" "No Remote Control process running as root" "clean"
fi

if [ -n "$DAEMON_PID" ] && [ "$DAEMON_PID" != "0" ] && { [ -d "$PROC_BASE/$DAEMON_PID" ] || kill -0 "$DAEMON_PID" 2>/dev/null; }; then
  DAEMON_UID=$(stat -c '%u' "$PROC_BASE/$DAEMON_PID" 2>/dev/null || ps -o uid= -p "$DAEMON_PID" 2>/dev/null | tr -d ' ' || echo "unknown")
  if [ "$DAEMON_UID" = "$UID_AGY" ]; then
    record "3.3_DAEMON_UID" "PASS" "Daemon running under expected UID $UID_AGY ($U)" "pid=$DAEMON_PID, uid=$DAEMON_UID"
  else
    record "3.3_DAEMON_UID" "FAIL" "Daemon running under unexpected UID: $DAEMON_UID (expected $UID_AGY)" "pid=$DAEMON_PID, uid=$DAEMON_UID"
  fi

  DAEMON_CMD=$(tr '\0' ' ' < "$PROC_BASE/$DAEMON_PID/cmdline" 2>/dev/null || ps -o args= -p "$DAEMON_PID" 2>/dev/null | tr -d '\n' || echo "")
  DAEMON_CMD_REDACTED=$(echo "$DAEMON_CMD" | sed -E 's/(token|key|secret|auth)[ =:][^ ]*/\1=<redacted>/Ig')
  echo "Daemon command line: $DAEMON_CMD_REDACTED"
else
  record "3.3_DAEMON_UID" "FAIL" "Could not determine running daemon PID" "MainPID=$DAEMON_PID"
fi

# 3.4 Daemon Environment & Proxy Persistence
UNIT_ENV=$(as_agy systemctl --user show "$UNIT" -p Environment --value 2>/dev/null || true)
DROPIN="$H/.config/systemd/user/$UNIT.d/10-proxy.conf"
if echo "$UNIT_ENV" | grep -q "18083" || ( [ -f "$DROPIN" ] && grep -q "18083" "$DROPIN" ); then
  record "3.4_DAEMON_ENV" "PASS" "Daemon environment has persisted 18083 proxy configuration" "dropin=$(test -f "$DROPIN" && echo 'yes' || echo 'no')"
else
  record "3.4_DAEMON_ENV" "FAIL" "Daemon environment missing 18083 proxy configuration" "env=$UNIT_ENV"
fi

sec "4. Listening Ports & Sockets Verification"
# Correlate actual PID, UID and socket associations covering TCP/UDP and IPv4/IPv6
AGY_PIDS=$(pgrep -u "$U" 2>/dev/null || true)
SS_ALL=$(ss -tulpne 2>&1)
SS_EC=$?

if [ $SS_EC -ne 0 ]; then
  record "4.1_NO_PUBLIC_LISTENERS" "UNKNOWN" "ss -tulpne command failed (exit=$SS_EC): $SS_ALL"
else
  # Identify sockets matching assisthub-agy UID
  UID_SOCKETS=$(echo "$SS_ALL" | grep -E "uid:$UID_AGY\b" || true)

  # Identify sockets matching any PID of assisthub-agy
  PID_SOCKETS=""
  if [ -n "$AGY_PIDS" ]; then
    PID_REGEX=$(echo "$AGY_PIDS" | paste -sd '|' - | sed 's/|/\\b|pid=/g; s/^/pid=/; s/$/\\b/')
    PID_SOCKETS=$(echo "$SS_ALL" | grep -E "$PID_REGEX" || true)
  fi

  ALL_AGY_SOCKETS=$(printf "%s\n%s" "$UID_SOCKETS" "$PID_SOCKETS" | sed '/^$/d' | sort -u)

  echo "Active sockets associated with $U (UID $UID_AGY):"
  if [ -n "$ALL_AGY_SOCKETS" ]; then
    echo "$ALL_AGY_SOCKETS"
  else
    echo "  (none)"
  fi

  # Check for public/wildcard or non-loopback listening sockets:
  # In ss -tulpne, $5 is Local Address:Port.
  # It must be loopback (127.* or [::1]).
  # If $5 is wildcard (0.0.0.0:, [::]:, *:) or non-loopback, it is unauthorized.
  UNAUTHORIZED_LISTEN=$(echo "$ALL_AGY_SOCKETS" | awk '$2 ~ /^(LISTEN|UNCONN)$/ {
    addr = $5
    if (addr ~ /^(0\.0\.0\.0:|\[::\]:|\*:)/) {
      print "WILDCARD: " $0
    } else if (addr !~ /^(127\.|\[::1\])/) {
      print "NON_LOOPBACK: " $0
    }
  }' || true)

  if [ -n "$UNAUTHORIZED_LISTEN" ]; then
    record "4.1_NO_PUBLIC_LISTENERS" "FAIL" "Unauthorized public or non-loopback listening socket owned by $U detected!" "$UNAUTHORIZED_LISTEN"
  else
    record "4.1_NO_PUBLIC_LISTENERS" "PASS" "No public or unauthorized listening sockets owned by $U" "verified TCP/UDP & IPv4/IPv6"
  fi
fi

sec "5. Filesystem & Access Boundaries"
# 5.1 Core DB read denial
CORE_DIR="${CORE_DIR:-/var/lib/assisthub-core}"
if [ -d "$CORE_DIR" ]; then
  if runuser -u "$U" -- ls "$CORE_DIR" >/dev/null 2>&1 || runuser -u "$U" -- test -r "$CORE_DIR" 2>/dev/null; then
    record "5.1_CORE_READ_DENIAL" "FAIL" "$U can access sensitive Core data at $CORE_DIR!" "access granted"
  else
    record "5.1_CORE_READ_DENIAL" "PASS" "$U cannot read Core directory $CORE_DIR" "access denied (exit!=0)"
  fi
else
  record "5.1_CORE_READ_DENIAL" "UNKNOWN" "Required directory $CORE_DIR not present on host; boundary cannot be verified" "directory absent"
fi

# 5.2 Production release write denial
LEAN_DIR="${LEAN_DIR:-/opt/assisthub-lean/current}"
if [ -d "$LEAN_DIR" ]; then
  if runuser -u "$U" -- test -w "$LEAN_DIR" 2>/dev/null; then
    record "5.2_LEAN_WRITE_DENIAL" "FAIL" "$U can write to production release at $LEAN_DIR!" "write granted"
  else
    record "5.2_LEAN_WRITE_DENIAL" "PASS" "$U cannot write to production release at $LEAN_DIR" "read-only (exit!=0)"
  fi
else
  record "5.2_LEAN_WRITE_DENIAL" "UNKNOWN" "Required directory $LEAN_DIR not present on host; boundary cannot be verified" "directory absent"
fi

# 5.3 Sensitive credentials file permissions
KEYRING_DIR="$H/.local/share/keyrings"
if [ -d "$KEYRING_DIR" ]; then
  K_MODE=$(stat -c '%a' "$KEYRING_DIR" 2>/dev/null || stat -f '%Lp' "$KEYRING_DIR" 2>/dev/null || echo "")
  K_OWNER=$(stat -c '%U:%G' "$KEYRING_DIR" 2>/dev/null || stat -f '%Su:%Sg' "$KEYRING_DIR" 2>/dev/null || echo "")
  if [ "$K_MODE" = "700" ] && [ "$K_OWNER" = "$U:$U" ]; then
    record "5.3_KEYRING_PERMS" "PASS" "Keyrings directory permissions restricted" "mode=$K_MODE, owner=$K_OWNER"
  else
    record "5.3_KEYRING_PERMS" "FAIL" "Keyrings directory has loose permissions" "mode=$K_MODE, owner=$K_OWNER"
  fi
else
  record_info "5.3_KEYRING_PERMS" "No local keyrings directory present" "absent"
fi

# 5.4 Filesystem isolation level check
SANDBOX_CHECK=$(as_agy systemctl --user show "$UNIT" -p ProtectSystem -p ProtectHome -p ReadOnlyPaths -p InaccessiblePaths 2>/dev/null || true)
echo "Systemd unit isolation directives: $SANDBOX_CHECK"
record_info "5.4_ISOLATION_LEVEL" "Isolation level recorded as UID_ISOLATION_ONLY (POSIX DAC per-UID; informational only, not security assertion)" "UID_ISOLATION_ONLY"

sec "6. Daemon Working Directory & Git Workspace"
# 6.1 Daemon process working directory
if [ -n "$DAEMON_PID" ] && [ "$DAEMON_PID" != "0" ] && [ -d "$PROC_BASE/$DAEMON_PID" ]; then
  ACTUAL_CWD=$(readlink -f "$PROC_BASE/$DAEMON_PID/cwd" 2>/dev/null || echo "unknown")
  if [ "$ACTUAL_CWD" = "$W" ]; then
    record "6.1_DAEMON_CWD" "PASS" "Daemon process cwd matches expected workspace: $W" "cwd=$ACTUAL_CWD"
  else
    record "6.1_DAEMON_CWD" "FAIL" "Daemon process cwd ($ACTUAL_CWD) does NOT match expected workspace ($W)" "actual=$ACTUAL_CWD, expected=$W"
  fi
else
  record "6.1_DAEMON_CWD" "UNKNOWN" "Cannot inspect daemon process cwd (process not running)" "pid=$DAEMON_PID"
fi

# 6.2 Workspace directory existence
if [ -d "$W" ]; then
  W_OWNER=$(stat -c '%U:%G' "$W" 2>/dev/null || stat -f '%Su:%Sg' "$W" 2>/dev/null || echo "unknown")
  record "6.2_WORKSPACE_DIR" "PASS" "Workspace directory exists with owner $W_OWNER" "$W"
else
  record "6.2_WORKSPACE_DIR" "FAIL" "Workspace directory $W does not exist" "missing"
fi

# 6.3 Git repository in workspace
IS_GIT=$(runuser -u "$U" -- git -C "$W" rev-parse --is-inside-work-tree 2>/dev/null || echo "false")
if [ "$IS_GIT" = "true" ]; then
  record "6.3_GIT_REPO" "PASS" "Git repository exists in workspace $W" "is-inside-work-tree=true"

  # 6.4 Remote origin connection
  ORIGIN_URL=$(runuser -u "$U" -- git -C "$W" remote get-url origin 2>/dev/null || echo "")
  ORIGIN_REDACTED=$(echo "$ORIGIN_URL" | sed -E 's#https://[^@]+@#https://<token>@#')
  if echo "$ORIGIN_URL" | grep -qE '^https://(github\.com|[^@]+@github\.com)/mor765504-gif/assisthub(\.git)?$' || \
     echo "$ORIGIN_URL" | grep -qE '^git@github\.com:mor765504-gif/assisthub(\.git)?$'; then
    record "6.4_GIT_REMOTE" "PASS" "Git remote origin strictly connects to github.com/mor765504-gif/assisthub" "$ORIGIN_REDACTED"
  else
    record "6.4_GIT_REMOTE" "FAIL" "Git remote origin ($ORIGIN_REDACTED) does not strictly match github.com/mor765504-gif/assisthub" "$ORIGIN_REDACTED"
  fi

  # 6.5 Git branch, HEAD, upstream tracking & working tree
  GIT_BRANCH=$(runuser -u "$U" -- git -C "$W" branch --show-current 2>/dev/null || echo "")
  GIT_HEAD=$(runuser -u "$U" -- git -C "$W" rev-parse --short=12 HEAD 2>/dev/null || echo "")
  GIT_UPSTREAM=$(runuser -u "$U" -- git -C "$W" rev-parse --abbrev-ref '@{u}' 2>/dev/null || echo "none")
  GIT_STATUS=$(runuser -u "$U" -- git -C "$W" status --porcelain 2>/dev/null || echo "")

  if [ -z "$GIT_BRANCH" ] || [ -z "$GIT_HEAD" ]; then
    record "6.5_GIT_BRANCH" "FAIL" "Git branch or HEAD cannot be determined" "branch=$GIT_BRANCH, head=$GIT_HEAD"
  elif [ "$GIT_UPSTREAM" = "none" ] || [ -z "$GIT_UPSTREAM" ]; then
    record "6.5_GIT_BRANCH" "FAIL" "Git upstream tracking branch is missing" "branch=$GIT_BRANCH, upstream=$GIT_UPSTREAM"
  else
    record "6.5_GIT_BRANCH" "PASS" "Git branch and HEAD are clearly defined with valid upstream tracking" "branch=$GIT_BRANCH, head=$GIT_HEAD, upstream=$GIT_UPSTREAM"
  fi

  if [ -z "$GIT_STATUS" ]; then
    record "6.6_GIT_WORKTREE_CLEAN" "PASS" "Git worktree has no uncommitted changes" "clean"
  else
    record "6.6_GIT_WORKTREE_CLEAN" "FAIL" "Git worktree has unexpected uncommitted changes" "$GIT_STATUS"
  fi
else
  record "6.3_GIT_REPO" "FAIL" "No git repository found inside workspace $W" "not a git repo"
  record "6.4_GIT_REMOTE" "FAIL" "Git remote cannot be checked (missing git repo)" "n/a"
  record "6.5_GIT_BRANCH" "FAIL" "Git branch cannot be checked (missing git repo)" "n/a"
fi

sec "7. Audit Logging (journald)"
JOURNAL_RAW=""
JOURNAL_EC=0
if command -v journalctl >/dev/null 2>&1; then
  JOURNAL_RAW=$(journalctl _SYSTEMD_USER_UNIT="$UNIT" -n 50 --no-pager 2>&1)
  JOURNAL_EC=$?

  if [ $JOURNAL_EC -ne 0 ] || [ -z "$JOURNAL_RAW" ]; then
    JOURNAL_RAW_ALT=$(journalctl --user-unit="$UNIT" -n 50 --no-pager 2>&1)
    if [ $? -eq 0 ] && [ -n "$JOURNAL_RAW_ALT" ]; then
      JOURNAL_RAW="$JOURNAL_RAW_ALT"
      JOURNAL_EC=0
    fi
  fi
else
  JOURNAL_RAW="journalctl command not found"
  JOURNAL_EC=127
fi

if [ $JOURNAL_EC -ne 0 ] || echo "$JOURNAL_RAW" | grep -qiE 'insufficient permissions|No journal files were opened|Permission denied'; then
  record "7.1_AUDIT_LOG_ACCESS" "UNKNOWN" "Daemon logs unreadable due to insufficient permissions or journald error" "exit=$JOURNAL_EC, err=$(echo "$JOURNAL_RAW" | head -2)"
else
  record "7.1_AUDIT_LOG_ACCESS" "PASS" "Audit identity has permission to read journald records" "exit=$JOURNAL_EC"

  JOURNAL_REDACTED=$(echo "$JOURNAL_RAW" | \
    sed -E -e 's/[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}/<redacted-email>/g' \
           -e 's/(token|secret|password|key|auth|bearer|cookie|sesskey)[ =:][^ ]*/\1=<redacted>/Ig')

  echo "Recent redacted daemon logs (last 10 lines):"
  echo "$JOURNAL_REDACTED" | tail -10

  HAS_EVENTS=$(echo "$JOURNAL_REDACTED" | grep -iE 'started|authenticat|stopping|stopped|failed|error|restart|exit' || true)
  if [ -n "$HAS_EVENTS" ]; then
    record "7.2_AUDIT_EVENT_TRACE" "PASS" "Daemon lifecycle events are traceable in journal" "$(echo "$HAS_EVENTS" | tail -3)"
  else
    record "7.2_AUDIT_EVENT_TRACE" "UNKNOWN" "HISTORICAL_AUDIT_UNAVAILABLE: No lifecycle start/stop/error events found in journal" "HISTORICAL_AUDIT_UNAVAILABLE"
  fi
fi

sec "Acceptance Summary"
TOTAL_CHECKS=$((PASS_COUNT + FAIL_COUNT + UNKNOWN_COUNT))
echo "Total checks: $TOTAL_CHECKS"
echo "PASS:    $PASS_COUNT"
echo "FAIL:    $FAIL_COUNT"
echo "UNKNOWN: $UNKNOWN_COUNT"
echo ""
for res in "${RESULTS[@]}"; do
  echo "  $res"
done
echo ""

if [ "$FAIL_COUNT" -gt 0 ]; then
  echo "OVERALL STATUS: FAIL (unmet security or health requirements detected)"
  exit 1
elif [ "$UNKNOWN_COUNT" -gt 0 ]; then
  echo "OVERALL STATUS: UNKNOWN (required checks could not be verified)"
  exit 2
else
  echo "OVERALL STATUS: PASS (all mandatory checks passed)"
  exit 0
fi
