# 基本运维指南

[English](OPERATIONS.md) · **简体中文** · [项目介绍](../README.zh-CN.md)

本指南适用于公开的前后端配套源码与已验证本地入口。`backend/` 内既有服务名、绝对路径、systemd 文件及带日期的服务器报告属于原环境；迁往新主机前须逐项核对。

## 运行结构

```text
浏览器（loopback HTTP、可信会话）
  -> frontend/server：界面与功能适配层
     -> 既有 CoreServiceHost：权限、状态、任务、回执
        -> SQLite + 私有 blobs（单一 writer）
     -> 显式配置的 Hermes / 外部 provider
```

隔离启动器创建一个临时 Core writer。生产环境应通过 [`create_application`](../frontend/server/shared/ui26_host.py) 复用既有 `CoreServiceHost`；不要对同一数据库再启动一个 writer。

## 安装与配置

按[快速开始](../README.zh-CN.md#快速开始)准备环境。确认所选解释器为 Python 3.11+，尤其注意 macOS 自带的旧版 `python3`。所有命令使用 `.venv/bin/python`。`requirements-convergence.txt` 固定 `httpx==0.28.1` 和 `PyYAML==6.0.3`；可选子系统的依赖与配置另见各组件文档。

| 输入 | 含义 |
|---|---|
| `--python` / `UI26_PYTHON` | 显式 Python 解释器，默认使用包装入口的解释器 |
| `--state-root` | 必填隔离状态目录；fixture 需要 `/tmp` 下新建目录 |
| `--port` | `18260`–`18269` 范围内的 loopback 端口，默认 `18260` |
| `--factory` | `live` 必填；可信宿主 Python 模块绝对路径，导出 `build(core_host, root, state_root)` |
| `sources.lock.json` | 源码基线与导入身份，不代表部署版本 |

根包装器不会自动读取 `.env`。子启动器会过滤继承的凭据、代理、生产 profile 和调度环境变量。可信 factory 必须显式读取所需配置，绑定身份、会话校验、原生服务和 provider 范围。凭据放在宿主私有密钥存储，不写入公开 checkout。

## 本地样例与测试会话

```sh
MIMI_STATE=$(mktemp -d /tmp/mimi-fixture.XXXXXX)
.venv/bin/python tools/superagent.py fixture --state-root "$MIMI_STATE" --port 18260
```

保持这个终端运行。`/tmp` 是必要约束，工坊 fixture 会拒绝其他目录。空目录会初始化 `.ui26-isolated.json`；已有目录必须有完全匹配的所有权标记。macOS 启动日志中的路径可能规范化为 `/private/tmp/...`。独立试验使用新的目录。

打开 `http://127.0.0.1:18260`。页面壳可匿名加载，功能 API 在认证前返回 `401 AUTH_REQUIRED`。仅在临时 fixture 中，在这个站点打开浏览器开发者工具，私下读取 `$MIMI_STATE/browser-session-token`，然后设置：

```js
document.cookie = 'ui26_test_session=PASTE_LOCAL_FIXTURE_TOKEN; Path=/; SameSite=Strict';
location.reload();
```

该文件权限为 `0600`；不要把值放进 issue、截图或日志。这是合成测试会话，不是生产登录方式。fixture 的外层模式为 `EXTERNAL_PROTOCOL_FIXTURES`；组合后的 App 为测试真实认证可能报告 `fixture: false`，判断运行环境应看启动器模式。

用 **Ctrl+C** 停止并确认端口关闭。排障时保留状态目录。fixture token 与会话是临时数据，重启时可能变化；临时目录不能作为生产持久存储。

## 健康检查与日志

在另一终端执行：

```sh
curl --fail --silent --show-error http://127.0.0.1:18260/api/health
curl --silent --output /dev/null --write-out '%{http_code}\n' \
  http://127.0.0.1:18260/api/features/preferences
```

预期健康接口包含 `host: ready`、功能列表与 `backends: not_probed`；匿名功能请求返回 **401**。健康接口只证明 HTTP 就绪，不证明 provider 健康、投递、任务完成或模型质量；这些结果应读取对应服务的回执和权威状态。

启动时输出 URL、模式、解释器、schema 版本和挂载功能的 JSON；访问日志及错误输出到终端。需要保留日志时：

```sh
mkdir -p .local/logs
.venv/bin/python tools/superagent.py fixture --state-root "$MIMI_STATE" \
  > .local/logs/fixture.log 2>&1
```

将此前台命令留在独立终端，用 Ctrl+C 停止。长期服务按部署环境配置日志轮转和保留周期。避免记录请求正文、cookie、token 和文档内容。根 CI 使用 GitHub 托管 runner，无需生产密钥。

## 真实服务的显式绑定

```sh
.venv/bin/python tools/superagent.py live \
  --factory /absolute/path/to/trusted_host.py \
  --state-root /absolute/path/to/new-isolated-state \
  --port 18260
```

factory 是可执行的可信代码，不是随意下载的配置文件。它须返回 `(app, cleanup)`，提供宿主拥有的身份、会话和 provider 绑定，并在 `cleanup` 释放资源。fixture factory 必须走显式 fixture 命令，不能静默冒充真实服务。

此入口仍创建隔离 Core 状态，不启动生产 gateway、消费者或调度器。既有生产部署应沿用现有宿主组合边界。Hermes 与可选采集/provider 需要独立安装运行时及显式配置。本次发布未实现公网域名适配：现有服务器仅监听 loopback，带 Host/Origin 检查；不要删除检查，也不要把通用反向代理片段称为已验证部署。

## 状态、备份与恢复

运行数据放在 Git checkout 之外，包括 Core SQLite、被引用的 blobs、宿主拥有的 memory authority/control 文件、适配器 spool 与投递回执、Hermes 状态及私有配置。源码克隆或 Git tag 不能替代业务数据备份。

既有 [`backup.snapshot`](../backend/core/assisthub_core/backup.py) 使用 SQLite backup API 和 blob 清单。启用 memory 的宿主须通过当前绑定的 writer/recovery guard 调用，遵守快照隔离边界；另起临时 Python 进程并不等效。不要直接复制运行中的 `.db` 当备份，不要漏掉引用 blobs，也不要删除 authority 标记绕过报错。

备份应加密、异机保存、限制访问，并按部署恢复目标保留多版本。在独立恢复目录核验 manifest 哈希和 SQLite 完整性。既有 `backup.restore` 会拒绝已有目标，并核验 blob 哈希、行数及数据库完整性。恢复后仍须进行宿主 authority 对账；归档 marker 不能证明当前授权。本次源码发布没有执行生产恢复演练。

## 更新与回滚

1. 更新前记录已部署提交、配置版本、schema、依赖版本及当前备份。
2. 在独立分支/worktree 拉取并检查差异和组件规则；本地 `main` 保持干净镜像。
3. 执行 `tools/verify_sources.py`、根工具测试、`tools/superagent.py check`、`tools/smoke_fixture.py` 及本次改动影响的测试。根 CI 只覆盖这些有界检查，不代表全部业务功能。
4. 通过正常 PR 集成。源码发布及合并不会部署服务；生产上线选择明确批准的版本并使用对应宿主流程。
5. 失败时保留日志、状态及结果不确定的回执，先确认 schema 兼容再切回已验证代码/配置。源码回滚用新 PR/revert，不 force-push 共享历史。

不要在代码回滚中丢弃新业务状态或重放结果不确定的外部动作。数据恢复是独立受控流程，不是 `git checkout` 的自动附带动作。

## 常见问题

| 现象 | 处理 |
|---|---|
| 缺少 `httpx` / `yaml` 或 Python 过旧 | 在选定 3.11+ venv 安装固定依赖，必要时传 `--python` |
| `prepare` 拒绝已有路径 | 检查 `frontend/.local/backend`，保留原路径，确认归属后处理 |
| `disposable /tmp root required` | fixture 使用新的 `/tmp/mimi-fixture.*` 目录 |
| 状态目录所有权错误 | 换用新的空目录，不删除其他环境的 marker |
| 端口占用 | 停止自己上次的 fixture，或改用 `18260`–`18269` 内空闲端口 |
| `401 AUTH_REQUIRED` | 配置可信宿主会话；只有 fixture 使用本地测试 cookie |
| `403 INVALID_HOST` / `INVALID_ORIGIN` | 使用准确 loopback 地址并保留边界校验 |
| 健康正常但功能不可用 | 检查对应宿主绑定/provider 和回执，HTTP 就绪不代表后端健康 |
| memory 当前 authority 错误 | 检查宿主恢复/authority 状态，不删除 guard 文件或绕过报错 |

## 延伸资料

- [Core 架构](../backend/docs/architecture/LEAN_CORE.md)与 [Core 模块](../backend/core/README.md)
- [原状态及证据入口](../backend/docs/program/NEXT.md)
- [公开导入验证](PUBLICATION.md)

## macOS 秘秘候选版

执行 `mac/build.sh "$PWD/.local/mac-install"` 构建外壳。第二个参数可指定经审查的配套源码导出目录：其中必须包含 Mimi harness 和前端，且不得包含 Git 元数据。先创建目标目录，再用 `python3 mac/install.py "$PWD/.local/mac-install/Mimi.app" "$HOME/Applications"` 安装；旧版应用会保留在同一目录。Mimi 数据目录（`~/Library/Application Support/Mimi`）位于应用包外。

取得审查后的导出包后，可用 `mac/setup_runtime.sh /导出包绝对路径` 在新的 Mimi 数据目录准备 Python 环境与固定版本内核。该命令目前依赖运行时 owner 尚在完善的接口，并需联网获取依赖和校验后的内核归档。请勿覆盖已有数据；安装失败后先保留并排查状态。

包含源码的外壳调用 Mimi 自有的 `deploy.mimi_cli.mimi_harness start`，并提供供应商、模型和工作目录配置界面。运行时和固定版本内核安装在 Mimi 私有数据目录；运行时 owner 正在完成安装、首次登录和供应商集成。目前的独立应用只是未签名、未公证的外壳，不含运行时和内核。通知桥、文件选择和下载仍需实机验收；页面加载不代表供应商可用。

升级前按上文使用绑定当前写入器的快照及权限状态协调流程备份并验证。恢复保留的旧版 `.app` 只回滚应用，不恢复业务数据；安装中断时安装脚本会恢复旧版。整包升级、运行中状态备份与恢复仍未验证。
