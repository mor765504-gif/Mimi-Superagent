#!/bin/bash
# 把仓库里的脚本与单元文件安装到系统位置。
#
#   cd /opt/runcaihub-infra && git pull && sudo scripts/install.sh
#
# 只覆盖脚本和 systemd 单元；不碰任何配置或密钥。
set -euo pipefail

SRC="$(cd "$(dirname "$0")/.." && pwd)"
[ "$(id -u)" -eq 0 ] || { echo "需要 root"; exit 1; }

echo "从 $SRC 安装"

install -m 755 "$SRC/scripts/status.sh"  /usr/local/bin/runcaihub-status
install -m 755 "$SRC/scripts/traffic.py" /usr/local/bin/runcaihub-traffic
echo "  ✓ /usr/local/bin/runcaihub-status"
echo "  ✓ /usr/local/bin/runcaihub-traffic"

for u in runcaihub-traffic.service runcaihub-v6src.service; do
  if [ -f "/etc/systemd/system/$u" ]; then
    install -m 644 "$SRC/templates/$u" "/etc/systemd/system/$u"
    echo "  ✓ /etc/systemd/system/$u"
  else
    echo "  - $u 未安装（跳过；需要时手动 install）"
  fi
done

systemctl daemon-reload
echo
echo "完成。跑 /usr/local/bin/runcaihub-status 验证。"
echo
echo "注意：sing-box 的配置（/etc/sing-box/config.json）和 Caddyfile"
echo "不在本脚本范围内——它们含密钥/服务定义，改动请用："
echo "  scripts/buildconfig.py  重新生成 sing-box 配置"
echo "  手动编辑 /etc/caddy/Caddyfile 后 systemctl reload caddy"
