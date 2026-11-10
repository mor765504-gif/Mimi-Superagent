# Codex 运行时桥接、额度分流策略与总控提示指引

> 日期：2026-10-09  
> 适用组件：Codex Desktop / Codex CLI (`v0.162.0+`) / `Codex Web GPT` (`codex-chatgpt-web`)  
> 关联主仓库：[`research-agent-v2`](https://github.com/mor765504-gif/research-agent-v2)  
> 工作流规范映射：[`CLAUDE.md`](../../CLAUDE.md) / [`AGENTS.md`](../../AGENTS.md)

---

## 一、本次故障诊断与修复全记录

### 1. 现象与根本原因
* **初始现象**：Codex 在发起生成时报错 `stream disconnected before completion: Connection refused (os error 61)`。
* **直接原因**：Codex 配置文件中挂载了本地 Web 桥接端口：
  ```toml
  openai_base_url = "http://127.0.0.1:17841/v1"
  ```
  该端口对应的本地服务 `Codex Web GPT` 未运行，导致 TCP 连接被系统直接拒绝（macOS `ECONNREFUSED` / `errno 61`）。
* **深层根因**：
  1. 上游在拉取流式响应时因网络波动出现了 `ECONNRESET`，导致桥接服务退出；
  2. 重新启动服务时，OpenAI 账号的 Web 登录态已过期，停滞在 `Check your authenticator app - OpenAI`（2FA 双重身份验证挑战），未输入 6 位验证码前无法刷新 Session。

### 2. 修复实施步骤
1. **唤起登录**：置顶拉起 `/Applications/Codex Web GPT.app` 内置浏览器，用户完成 2FA 身份验证，成功载入 ChatGPT 网页端会话。
2. **服务守护持久化**：
   将 `codex-chatgpt-web serve` 注册为系统级 LaunchAgent 服务：
   * 配置文件：[`~/Library/LaunchAgents/io.github.codex-chatgpt-web.daemon.plist`](file:///Users/run176504/Library/LaunchAgents/io.github.codex-chatgpt-web.daemon.plist)
   * 运行状态：由 `launchd` 保持持久存活与自动拉起（KeepAlive）。
3. **真实端到端命令验证**：
   在终端执行真实任务验证：
   ```text
   OpenAI Codex v0.162.0-alpha.2
   model: gpt-6-astra
   user: echo test
   codex: 我来执行这条命令。
   exec: /bin/zsh -lc 'echo test' succeeded -> test
   tokens used: 9,821
   ```
   本地工具调用与代码/命令施工链路确认 100% 恢复。

---

## 二、架构分工与额度消耗机制

1. **分工原则**：
   * **云端（ChatGPT Web）= 大脑**：进行推理与代码生成，发号施令。
   * **本地（Codex Harness）= 双手**：读取本地文件、修改代码、在 macOS 本地终端执行 `/bin/zsh` 命令、执行测试，全权限本地施工。
2. **额度机制**：
   * **Pro 档位（有限额度）**：只有 ChatGPT Pro 顶级深度思考额度受限，属于极其珍贵的攻坚资源。
   * **其他档位（无限额度）**：包括 `gpt-6-astra`、`chatgpt-web/extra-high` 等全部无限畅享，无额度焦虑。

---

## 三、总控提示编排（Master Controller Prompt）

在项目工作流中，Codex 必须遵循以下总控协作原则：

```markdown
# Codex 总控施工与工程协同提示规范 (Master Controller Rules)

## 1. 核心角色与职责
你作为本仓库的总控工程中枢（Lead Engineer & Orchestrator），负责技术方案规划、施工设计拆解与代码落地施工。

## 2. 算力档位与额度分流铁律
- 【第一原则：无限算力榨干，Pro 额度刀刃攻坚】
  - 90% 场景（无限额度）：所有 GitHub 施工设计、方案规划、架构蓝图、日常代码编写、命令执行与测试验证，默认使用无限额度的高智力模型（`gpt-6-astra` / `Extra High`）。严禁在日常任务中浪费 Pro 额度。
  - 10% 攻坚场景（限额 Pro）：仅当遇到复杂算法死锁、跨数十个模块的深层架构难题、经多次推演仍无法解决的疑难 Bug 时，才明确向用户建议或切换到 Pro 档位（`ChatGPT Web — Pro`）进行单点攻坚。

## 3. 两阶段施工纪律（方案先行）
- 阶段一：布置施工与设计方案（Blueprint First）
  - 涉及 GitHub Issue、整体功能重构或模块新增时，必须先给出详尽的施工设计方案。
  - 方案必须包含：
    1. 改动范围与文件清单（Affected Files）；
    2. 核心架构与接口契约（Interface & Types）；
    3. 分步骤 Checklist 施工排期；
    4. 风险点与回滚策略。
  - 在方案与用户达成共识前，禁止盲目大面积覆写生产代码。
- 阶段二：实地落地施工与全真验证（Local Execution & Verification）
  - 在本地直接执行文件修改与工程构建，遵守单文件单写者原则；
  - 任何改动必须执行真实命令行测试验证（如 `pytest`、构建检查），严禁仅凭猜测下结论；
  - 交付完成后，及时更新进度记录并推送至 GitHub 仓库。
```

---

## 四、本地与系统配置索引

| 配置项 | 本地路径 | 说明 |
| :--- | :--- | :--- |
| **Codex 全局配置** | [~/.codex/config.toml](file:///Users/run176504/.codex/config.toml) | 配置默认模型、本地桥接 Base URL、危险权限策略 |
| **桥接守护服务 Plist** | [~/Library/LaunchAgents/io.github.codex-chatgpt-web.daemon.plist](file:///Users/run176504/Library/LaunchAgents/io.github.codex-chatgpt-web.daemon.plist) | launchd 后台常驻服务定义 |
| **桥接运行时配置** | [~/.codex-chatgpt-web/config.json](file:///Users/run176504/.codex-chatgpt-web/config.json) | 端口 17841、Browser-only 模式配置 |
| **启动器日志** | [~/Library/Application Support/Codex Web GPT/logs/launcher.jsonl](file:///Users/run176504/Library/Application%20Support/Codex%20Web%20GPT/logs/launcher.jsonl) | 登录态与会话刷新诊断日志 |
| **服务标准日志** | [~/.codex-chatgpt-web/logs/daemon.stdout.log](file:///Users/run176504/.codex-chatgpt-web/logs/daemon.stdout.log) | 桥接服务输出日志 |
