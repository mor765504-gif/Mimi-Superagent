# 收敛工程交付记录 — 2026-10-01（C7）

只记录本轮实际完成范围。代码合并、部署与真实用户验收分开写；unknown 保持 unknown。

## 基线与提交

- 起点：main `2e5fda1`（对设计发布 `e4d03749` 的 5 个 Luna 提交已吸收为现行事实，见 [CONTROL §2](../plans/2026-10-01-convergence/CONTROL.md)）。
- 分支 `claude/fervent-dirac-pdv3fw`，**尚未合入 main，尚未部署**：

| 包 | 提交 | 内容 |
|---|---|---|
| C0 | `4825cad` | 权威文档对账；2026-09-29 计划及交接归档，有效决定/未验收项迁入 NEXT §9；SERVER_STATE 2026-10-01 对账段 |
| C2/C3 事实 | `7510a8d` | 工具暴露、provider 路径、用量来源只读事实 |
| C2 | `f35bac8` | Core 工具 allow-set 等效固定（38 个，含 3 个订阅写工具）；sre collector 观测 `/etc/assisthub-mcp` 变量名、school runtime 键、`p34-code` 指针、Hermes 补丁 marker（仅 marker_only）、声明与实际 tools/list；frugal 人设比对源更正；maint cron 去重 |
| C1 | `b22e7e1`、`5c4c911` | waiting socket 测试改为受控时钟；两项 e4d03749 基线失败判定为过时断言并最小更正；Linux 可移植性；p34_host 漏收集的 14 个测试恢复；`convergence-tests` 必需 CI |
| C3 | `21e9eab`、`26c5f55` | usage_bridge 按来源/epoch 计量、持久 pending 区间（修复接受后崩溃重复计、计数回退少计、token 迟到丢失、双库碰撞、别名重复、首次接入一律建基线）；`deepseek:None` 改为本地 uuid；`get_ai_cost` call_count 按真实调用数 |
| C5 | `9cad536` | `assess_mail` / `still_valid` 逐项对账判断（不写业务状态，waiting 只 received）；只读配对回放 harness（写/发即失败，来源不齐 non_comparable）；brief 可选 reconcile 字段 |
| C6 | `840d1b3` | 影子链、旧 08:00 早报、`vps/` 消费方普查与分类；未停用、未删除 |
| C4 | `255e7d4`、`e2021d3` | 邮件分阶段检查点（提取→核验→Core 回执），核验失败不重提取、Core 宕机只重送、失败件 5 次后列队；`reanalyze` CLI（默认预览、需范围/原因/规则版本/上限）；backfill 语义不变；垃圾/废纸篓学校邮件照常读取；核验 usage 不丢 |

## 实际测试

- 最终集成树，非 root 运行 `.github/scripts/run_required_tests.py`：13 个必需套件 **1513 collected / 1489 passed / 24 skipped（全部在 OPTIONAL 名单：需真实 Hermes 或私有材料）/ 0 failed**。
- GitHub Actions `convergence-tests`：run #1 失败（runner 上 `/usr/share` 组可写触发 preflight 拒绝，测试夹具问题，`5c4c911` 修正）；run #2 于 `5c4c911` 通过。之后提交以本地同一脚本验证，GitHub 结果见分支最新 run。
- 未运行：24 个 OPTIONAL 测试；任何生产、真实 Gmail、DeepSeek、Luna、Core 调用。

## 生产部署 — 2026-10-01 20:28 +08

用户授权后经 GitHub Actions `vps-run`（run 36861918444，`ops/mimi-deploy` @ `7794926`，脚本 `deploy/gha/convergence.sh`）部署：

- Lean `current` → `779492620b06-convergence`（上一版 `8600c41e4bec-closeout`）；schema 16 不变，ping ok；Core 快照 `/var/lib/assisthub-core/backups/pre-convergence-20261001T1228Z`，counters/mail state/unit/sre 备份在 `/root/runcaihub-backups/convergence-20261001T1228Z`。
- 用户决定已生效：三个订阅写工具挂起（新 release `tools/list` = 35）；用量 bridge 迁到 v2 状态（default 沿用原 id，未重复入账），ai-daily / frugal / link-intake / maint / school 以 baseline 接入，school 新增独立 timer。
- Core、drain、mail-watch、share-intake、Hermes 网关重启后 active；新 sre collector 安装并运行一次。
- **回归**：`assisthub-school` 处于 failed——其 unit `Requires=assisthub-core`，快照前停 Core 时被连带停止，脚本未重新启动它（已识别的脚本缺陷）。恢复需要在主机执行 `systemctl reset-failed assisthub-school && systemctl start assisthub-school`；本会话的恢复推送被权限拦截，待用户处理。
- 部署时只读观察：mail watcher `DEEPSEEK_BASE_URL` 主机为 `api.deepseek.com`（DeepSeek 官方 API，非 OpenRouter）；default delegation 子代理 `provider: deepseek`；影子链近 14 天 API 日志中 `/v1/secretary/brief` 0 次（该接口是否写访问日志未知），三条健康行仍 active，近 7 天入队 27 / 结果 26。
- 用户真实验收：未进行。

## 部署与用户验收

- 见上节：已部署（school 回归待恢复）；无真实外发。
- 已有、非本轮的生产事实（带日期来源）：public-research Luna High + DS fallback 已于 2026-10-01 17:18 +08 启用；真实用户 Lark → research → 收件端到端仍未验收。

## 成本 / 用量覆盖

- 已在代码中保证：Luna attempt `openai-codex`/`subscription`/cost `unknown`；每次 attempt 一条记录；fallback DS 单独记录；intelligence 直报不经 bridge 重复。bridge 的重复计/少计缺陷已修（未部署）。
- 仍未覆盖：生产 `assisthub-usage-hermes` 只读 default profile 的 state.db，其他 profile、school、delegation 子代理用量 **未计量**（需按来源显式 `--first-run` 接入，属部署决定）；测量基线与七天观察尚未开始；OpenRouter DeepSeek 价格仍 estimated；`unknown_cost_calls` 仍按行计。

## unknown / pending_decision / live_pending

- pending_decision：敏感 provider 白名单与未知端点（mail watcher `DEEPSEEK_BASE_URL`、default delegation 子代理 Hermes 内置 deepseek 端点、school provider env、shadow worker）；是否挂起三个订阅写工具；影子链停用/删除；第二邮箱自动对账。
- live_pending：C2 collector、C3 bridge、C4 邮件阶段、C5 对账（另需接线并满足 C5 切换门槛）均待部署后观测；mail watcher 部署后待处理邮件会各做一次完整提取。
- unknown：`/etc/assisthub-mcp/luna.env` 与 school runtime 内容（mirror 不覆盖，C2 collector 部署后可见变量名）；Hermes 补丁是否实际安装；`/v1/secretary/brief` 调用方；影子 worker 生效代码 `0a95405a`。
- 已知未处理：school 窗口位于独立 HOME（`/var/lib/assisthub-school`），sre drift 根本不比对其人设与配置（观测缺口，非映射错误）；`deploy/hermes` 配置模板落后生产（记录于 CONTROL C2）；主机磁盘 86%（Core `host` degraded）。

## 回滚

- 分支未合并：不合并即无影响。合并后按包 `git revert`（每包独立提交）。
- 若日后部署：C3 写 v2 counters 文件，旧代码不可读——回退时恢复部署前 counters.json 备份，否则旧代码按“状态缺失”建基线（丢一个区间，不重复计）。C4 新增 `mail-stages/` 目录，旧代码忽略，`state.json` 兼容。C2 collector/Core allow-set 回退即恢复原观测与原工具面（工具面本就相同）。
