# 秘秘早报（Hermes cron）

`morning-brief.md` 是 07:45 早报 cron（`default` profile，job `5d277fdeeba3`）提示词的正本。服务器上 job 里的 prompt 从这里复制，不在服务器上直接改。

## 输出格式

三段依次为邮件、今天该干嘛、需要润拍板。固定安排带钟点，今日工作用清单写约需时长和截止日期；昨日未完问挪到哪天，排不下的说明还缺几小时。确认通知附证据句，锁定日重排逐日说明。通常不超过 25 行，多余普通事项写“另有 N 条，问我就列”；末行始终保留“已替你收掉”，实际收尾附邮件证据，未处理则写无。

示例（周三，2026-09-30；教学周仅作示例，实际照当日数据）：

```text
早安｜9/30｜第 9 周
一、邮件
- 过去 24 小时没有重要新邮件。
二、今天该干嘛
固定安排
- 10:00–12:00 MGW3681 Tutorial
- 14:00–16:00 BTW3201 Tutorial
今天要做完
- □ MGM3782 A2｜约 2 小时｜截止 10/5
三、需要润拍板
- Clayton 预出发说明会｜时间未明｜主题《Pre-departure session》。证据：邮件注明活动在 Clayton 校区，未说明是否适用于你；请确认。
已替你收掉：MKW1120 小组分工（9/29 发给组员，主题《分工表》，内容与任务吻合）。
```

## 为什么有「第零步」

2026-09-30 的早报还在催已经办完的事：
- 润 9/29 已经把 CUHK 材料发给 Frances，早报还排着「打包发 Frances」和「Exchange application documents submission deadline」。
- Monash Abroad（Ewan）9/28 就回了信，等待项还是逾期。
- 9/28 已经落地吉隆坡，行李清单还挂在逾期里。

旧提示词只让早报读 Core。cron 的 toolset 里也没有 Gmail，所以它看不到已发送的信，也看不到对方的回信。确定性邮件对账正在并行建设，部署前保留第零步：先用两个邮箱的已发送和回信跟仍开放的任务、等待项对账，再写正文。它只能做两个写操作：`complete_task`，以及用 `update_waiting` 把等待项改成 `received`；不能调用 `move_day_plan`。写入后刷新列表，收尾事项在末行附证据；等待项仅说明收到回信。上游已经处理的项目不重复处理，只有成功记录和证据齐全才报告。

新 Core 的 `get_brief.schedule` 提供 `today_commitments`、`today_work`、`unfinished_yesterday` 和 `unplaced`，`get_schedule.day_plans` 按日期分组。缺少 `today_work` 字段的旧 Core 仍列今天的课、日程、到期/逾期任务及未来 7 天未交的 Moodle 作业，空清单不触发回退。学校邮件通知中的 `confirm` 必须随 `change` / `cancellation` 一起传到早报，并保留 `evidence`；确认通知不能沿用普通通知的截断上限，否则提示词无法列全。日程结果须包含 `changed_locked_days`。这些是集成契约，本次提示词修改不代表它们已经部署。

## 润的纠正怎么进早报

早报每次都是全新的会话，读不到对话端的聊天记录和记忆。润在对话里纠正早报时，秘秘会用 `upsert_context` 把纠正写进 Core 的上下文登记，`domain=brief`，写法见 `core/hermes_config.sample.yaml` 里的 `agent.system_prompt`。早报每天第一步就读 `get_context`，照这些规则写。

## 只留一份早报

2026-09-30 起停用 `assisthub-lark-brief.timer`，也就是 08:00 那张把 `get_brief` 原样渲染出来的代码卡片。它和 07:45 的早报内容重复，也不对账。单元文件还在，要恢复就执行 `systemctl enable --now assisthub-lark-brief.timer`。

## cron 能用的 Gmail 是只读的

早报没人在旁边看，所以不能给它发信和改标签的工具。`adapters/google_workspace_mcp` 在设置 `GWS_READ_ONLY=1` 时，只列出并执行读取类工具。`~/.hermes/config.yaml` 里给 cron 单独加两个 server，toolset 只给 cron 用：

```yaml
mcp_servers:
  google-workspace-ro:            # 复制 google-workspace 那一项，env 里加一行
    env:
      GWS_READ_ONLY: '1'
  google-workspace-monash-ro:     # 复制 google-workspace-monash 那一项，env 里加一行
    env:
      GWS_READ_ONLY: '1'
platform_toolsets:
  cron:
  - mcp-google-workspace-ro
  - mcp-google-workspace-monash-ro
```

`feishu` 的 toolset 不变。

## 本地检查

只使用 Python 3.11 标准库，在仓库根目录执行：

```bash
python3.11 deploy/hermes/cron/check_prompt.py
PYTHONDONTWRITEBYTECODE=1 python3.11 -m unittest discover -s deploy/hermes/cron -p 'test_check_prompt.py' -v
```

检查器按文字检查必需字段和权限约束原句，缺项返回非零；不验证模型实际输出、工具运行权限或手机显示。示例为虚构输出，教学周必须取 `attendance.week`，不按日期推算。

## 部署

1. 把 `adapters/google_workspace_mcp` 更新到 `/opt/assisthub-google-mcp/current`。
2. 按上面的写法改 `config.yaml`，先备份成 `config.yaml.bak-brief-*`。
3. 先备份 `~/.hermes/cron/jobs.json`，再以 `hermes` 用户执行 `hermes cron edit 5d277fdeeba3 --prompt "$(cat morning-brief.md)"`。不要手改 jobs.json：它有跨进程锁，属主也不能变。
4. 重启 gateway，这样新的 MCP server 才会加载。
5. 手动跑一次这个 job，检查四件事：
   - 已发出或已回信的事项不再出现在第 2 段；
   - 固定安排带钟点、今日工作不带钟点，拍板段列全确认通知及锁定日重排；
   - 最后一行列出了实际收尾和依据，未处理时写无；
   - 日志里没有其他写入，包括 `move_day_plan`、`gmail_send`、`gmail_modify` 或 `gmail_bulk_modify`。
