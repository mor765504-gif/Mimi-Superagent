#!/usr/bin/env bash
# 环境体检 / 一次性安装。用法：bash setup.sh [--check]
set -u

CHECK=0
[ "${1:-}" = "--check" ] && CHECK=1
SKILL_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="$SKILL_DIR/.venv/bin/python"

ok()   { printf '  \033[32m✓\033[0m %s\n' "$1"; }
bad()  { printf '  \033[31m✗\033[0m %s\n' "$1"; }
note() { printf '    %s\n' "$1"; }

echo "== 依赖体检 =="

# ffmpeg：PATH → 常见目录 → venv 里的 imageio-ffmpeg
FF=""
if [ -n "${FFMPEG:-}" ] && [ -x "${FFMPEG}" ]; then FF="$FFMPEG"; fi
if [ -z "$FF" ]; then FF=$(command -v ffmpeg 2>/dev/null || true); fi
if [ -z "$FF" ]; then
  for c in /opt/homebrew/bin/ffmpeg /usr/local/bin/ffmpeg "$HOME/.local/bin/ffmpeg"; do
    [ -x "$c" ] && FF="$c" && break
  done
fi
if [ -z "$FF" ] && [ -x "$PY" ]; then
  FF=$("$PY" "$SKILL_DIR/scripts/ffbin.py" 2>/dev/null || true)
fi
if [ -n "$FF" ] && [ -x "$FF" ]; then ok "ffmpeg  $FF"; else bad "ffmpeg 未找到（setup 会装 imageio-ffmpeg 自带的静态版）"; fi

# B 站接口连通性（比 Chrome 重要得多）
CODE=$(curl -s --noproxy '*' -m 10 -H 'User-Agent: Mozilla/5.0' \
  'https://api.bilibili.com/x/web-interface/view?bvid=BV1ne411n7Vc' \
  | "$PY" -c "import json,sys;print(json.load(sys.stdin).get('code'))" 2>/dev/null || echo err)
if [ "${CODE}" = "0" ]; then ok "B 站 API 可达（view 返回 code=0）"; else bad "B 站 API 不通（code=${CODE}），检查网络/代理"; fi

CKFILE="$HOME/.config/bili-video-teardown/cookie"
if [ -n "${BILI_COOKIE:-}" ] || { [ -f "$CKFILE" ] && [ -s "$CKFILE" ]; }; then
  ok "登录态已就绪（能拿 1080P + CC 字幕）"
else
  note "无登录态：清晰度封顶 480P，CC 字幕拿不到（弹幕/评论不受影响）"
  note "要 1080P/字幕：printf 'SESSDATA=xxx; bili_jct=xxx\\n' > $CKFILE && chmod 600 $CKFILE"
fi

if command -v uv >/dev/null 2>&1; then ok "uv      $(command -v uv)"; else
  if command -v python3 >/dev/null 2>&1; then ok "python3 $(command -v python3)（无 uv，用 venv）"; else bad "uv 和 python3 都没有"; fi
fi

[ "$CHECK" = "1" ] && exit 0

echo "== 安装 =="
# 这个 skill 只要标准库 + 静态 ffmpeg，不需要 playwright / 浏览器
if command -v uv >/dev/null 2>&1; then
  uv venv "$SKILL_DIR/.venv" >/dev/null 2>&1 || true
  VIRTUAL_ENV="$SKILL_DIR/.venv" uv pip install imageio-ffmpeg
else
  [ -d "$SKILL_DIR/.venv" ] || python3 -m venv "$SKILL_DIR/.venv"
  "$PY" -m pip install -q --upgrade pip
  "$PY" -m pip install -q imageio-ffmpeg
fi

if [ -z "$FF" ]; then
  FF=$("$PY" "$SKILL_DIR/scripts/ffbin.py" 2>/dev/null || true)
  [ -n "$FF" ] && note "静态 ffmpeg: ${FF}（frames.sh 会自动找到，不用进 PATH）"
fi

echo "== 完成 =="
note "不需要浏览器：B 站走开放接口，抓一条 17 分钟的片子约 30–60 秒"
note "下一步：$PY $SKILL_DIR/scripts/fetch.py \"<链接>\" --out ./片子 --comments 20"
