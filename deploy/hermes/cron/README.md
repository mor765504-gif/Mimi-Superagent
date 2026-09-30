# 秘秘早报（Hermes cron）

`morning-brief.md` 是 07:45 早报 cron（`default` profile，job `5d277fdeeba3`）提示词的正本。服务器上 job 里的 prompt 从这里复制，不在服务器上直接改。

## 为什么有「第零步」

2026-09-30 的早报还在催已经办完的事：
- 润 9/29 已经把 CUHK 材料发给 Frances，早报还排着「打包发 Frances」和「Exchange application documents submission deadline」。
- Monash Abroad（Ewan）9/28 就回了信，等待项还是逾期。
- 9/28 已经落地吉隆坡，行李清单还挂在逾期里。

旧提示词只让早报读 Core。cron 的 toolset 里也没有 Gmail，所以它看不到已发送的信，也看不到对方的回信。Core 本身也不会从这两类信里推出「办完了」。现在早报先用两个邮箱的已发送和回信跟任务、等待项对一遍账，再写正文。它只能做两个写操作：`complete_task`，以及把等待项改成 `received`。每一条都会在早报最后一行列出依据。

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

## 部署

1. 把 `adapters/google_workspace_mcp` 更新到 `/opt/assisthub-google-mcp/current`。
2. 按上面的写法改 `config.yaml`，先备份成 `config.yaml.bak-brief-*`。
3. 先备份 `~/.hermes/cron/jobs.json`，再以 `hermes` 用户执行 `hermes cron edit 5d277fdeeba3 --prompt "$(cat morning-brief.md)"`。不要手改 jobs.json：它有跨进程锁，属主也不能变。
4. 重启 gateway，这样新的 MCP server 才会加载。
5. 手动跑一次这个 job，检查三件事：
   - 已发出或已回信的事项不再出现在第 2 段；
   - 最后一行列出了关掉的事项和依据；
   - 日志里没有 `gmail_send`、`gmail_modify` 或 `gmail_bulk_modify` 的调用。
