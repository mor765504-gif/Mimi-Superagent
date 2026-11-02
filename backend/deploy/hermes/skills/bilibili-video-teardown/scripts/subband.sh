#!/usr/bin/env bash
# 字幕带速读：把一段时间的画面裁成"只有字幕条"的横带，按秒拼成一张大图。
# 用途：知识区视频的旁白字幕是烧进画面的，抽帧间隔太大会漏原话；这个能逐秒抄台词。
# 用法：bash subband.sh <video> <起始秒> <时长秒> <out.jpg> [每条高度=110] [列数=3]
set -euo pipefail

SKILL_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$SKILL_DIR/.venv/bin/python"
[ -x "$PY" ] || PY="$(command -v python3)"

VIDEO="${1:?video}"; SS="${2:?起始秒}"; DUR="${3:?时长秒}"; OUT="${4:?out.jpg}"
BAND="${5:-110}"; COLS="${6:-3}"

FF=$(FFMPEG="${FFMPEG:-}" "$PY" "$SKILL_DIR/scripts/ffbin.py" 2>/dev/null || true)
[ -n "$FF" ] || FF=$(command -v ffmpeg 2>/dev/null || true)
[ -n "$FF" ] || { echo "缺 ffmpeg：先跑 bash $SKILL_DIR/scripts/setup.sh"; exit 1; }

# 画面高度（用于把字幕条定位到下方 1/4）
H=$("$FF" -hide_banner -i "$VIDEO" 2>&1 | grep -m1 -o '[0-9]\{3,4\}x[0-9]\{3,4\}' | head -1 | cut -dx -f2 || true)
[ -z "${H:-}" ] && H=480
Y=$(( H - BAND - 10 ))
ROWS=$(( (DUR + COLS - 1) / COLS ))

"$FF" -hide_banner -loglevel error -y -ss "$SS" -t "$DUR" -i "$VIDEO" \
  -vf "fps=1,crop=iw:${BAND}:0:${Y},tile=${COLS}x${ROWS}:padding=3:color=black" \
  -frames:v 1 -q:v 3 "$OUT"

echo "[✓] $OUT  （${SS}s 起 ${DUR}s，每秒一条，${COLS}x${ROWS}）"
