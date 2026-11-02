# 每用户 IPv6 入口下线（2026-09-26）

2026-09-19 为每个用户加了独立 IPv6 入口：网卡上的 `2400:8d60:6::a1/b2/c3`、`runcaihub-v6src` 固定出站源地址，订阅里的 `HK-REALITY-V6`、`AI-REALITY-V6`。

## 为什么下线

- 在 sing-box 日志的保留范围里（约 13 小时），IPv6 连接共 307 次，全部来自 VPS 自己的 `::a1`（每 5 分钟一次的节点回环自测）。真实客户端只有 2 次 IPv6 尝试，来自电信移动网络 `240e:47f…`，都以 REALITY `processed invalid connection` 失败。
- 2026-09-24 的记录结论相同：大陆到该前缀的 IPv6 路径不通，服务器侧修不了（见 `kr-upstream-lark-cdn-2026-09-23.md`“IPv6 入口现状”）。

## 改了什么

- v2 订阅（线上模式）不再生成 V6 节点：HK 组为 `HK-REALITY-V4, HK-HY2`，`AI-AUTO` 为 `AI-REALITY-V4, AI-HY2, KR-AI`。
- 删除 `addv6.sh`、`v6src.sh`、`verify-v6.py`、`runcaihub-v6src.service`；netplan 模板去掉三个用户地址。
- 服务器：删除 `::a1/b2/c3`，停用并删除 `runcaihub-v6src`。机房分配的主地址 `2400:8d60:6::7174:98aa` 保留，服务器照常可以访问 IPv6 站点。

## 保留

- legacy 回滚格式与冻结基线测试不变，仍含 V6 节点。回滚到 legacy 后，V6 节点连不上，但 HK 组会自动回落到 V4。
- 凭据里每个用户的 `v6` 字段保留，供 legacy 渲染使用。
