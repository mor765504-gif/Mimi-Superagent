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

## macOS 秘秘准备版

统一入口为 `mac/release.py`。包包含配套源码、应用、安装脚本和构建清单；Python 运行时及固定内核另行安装。只有外壳的应用或 ZIP 不是完整安装。最终构建必须使用 C0 提供的已审查脱敏导出，不使用私有准备副本。

```sh
python3 mac/release.py prepare --source /审查导出绝对路径 --output /新包绝对路径
python3 /新包绝对路径/mac/release.py verify --package /新包绝对路径
mkdir -p "$HOME/Applications"
python3 /新包绝对路径/mac/release.py install --package /新包绝对路径 --apps "$HOME/Applications" --setup --python /python3.13绝对路径
python3 /新包绝对路径/mac/release.py verify --package /新包绝对路径 --runtime "$HOME/Library/Application Support/Mimi/runtime/bin/python3"
```

安装需要 Python 3.11–3.13、pip，并需联网获取依赖及校验后的固定内核。若已有对应固定归档，可传入 `--kernel-archive /归档绝对路径.tar.gz`；现有 harness 仍会核验固定 SHA-256。安装拒绝覆盖已有状态。失败可能留下部分私有目录，应先保留排查，再用新目录重试；不要覆盖已有数据。默认目录为 `~/Library/Application Support/Mimi`。Finder 隔离验收时，构建加入 `--test-home /简短测试目录绝对路径`，安装时传入相同的 `--home`；该包使用独立标识和非持久网页存储。路径过长可能超过 Unix socket 限制。

`release-manifest.json` 记录实际源码树哈希、内核固定版本、可执行文件哈希、架构、二进制最低 macOS、应用标识及直接依赖；`verify` 核验源码和脚本哈希、签名，并使用应用相同的私有验证工具路径检查所选运行时和依赖。本地包为 ad hoc 签名，未使用 Developer ID、未公证；签名校验不等于 Gatekeeper 验收。首次配置使用现有校验，修改后须主动重新启动才生效。停止会提示任务可能中断；关闭窗口会让服务继续运行。日志和重连在菜单中。本地登录、文件选择、下载和通知需物理验收，不能以无界面请求代替。

可选工具可使用 [Homebrew](https://docs.brew.sh/Installation) 的 `brew install node@22 poppler ffmpeg` 安装（[Node 22](https://formulae.brew.sh/formula/node@22)、[Poppler](https://formulae.brew.sh/formula/poppler)、[FFmpeg](https://formulae.brew.sh/formula/ffmpeg)）。安装时会发现已知位置的可执行文件，在秘秘私有目录记录已验证的绝对路径、版本及哈希。Finder 启动只使用逐项验证的私有工具入口和系统路径，不修改全局 PATH 或 HOME。工具菜单显示已配置及缺失项，可选择 Node。缺少 Node 时会提示交互卡片不可用；文件变化或失效后需重新配置，并在需要时重新启动。Hermes 浏览器自动化还需适配后端，例如 [agent-browser](https://agent-browser.dev/installation)：`brew install agent-browser` 后执行 `agent-browser install`，会下载浏览器；仅发现 Chrome 不代表后端可用。可选航班 provider 使用独立的 `backend/adapters/flight_compare/requirements-provider.txt` 和 Python 环境；若审查导出包含该文件，可执行以下命令准备其依赖和浏览器（需要联网）：

```sh
MIMI_SOURCE="$HOME/Applications/Mimi.app/Contents/Resources/source"
/python3.13绝对路径 -m venv "$HOME/Library/Application Support/Mimi/optional-flight"
"$HOME/Library/Application Support/Mimi/optional-flight/bin/python3" -m pip install -r "$MIMI_SOURCE/backend/adapters/flight_compare/requirements-provider.txt"
"$HOME/Library/Application Support/Mimi/optional-flight/bin/python3" -m playwright install chromium
```

上述浏览器安装参照 [Playwright 说明](https://playwright.dev/python/docs/browsers)；host 绑定及产品集成仍须单独验证。可选环境不包含在 Mimi 状态备份中。

### 工具配置与检查

应用的 **工具** 菜单显示已配置及缺失的工具，并可选择 Node。PDF、媒体和浏览器等可选工具可通过已安装助手配置；以下命令只操作指定的秘秘私有目录：

```sh
MIMI_HOME="$HOME/Library/Application Support/Mimi"
MIMI_APP="$HOME/Applications/Mimi.app"
MIMI_PY="$MIMI_HOME/runtime/bin/python3"
"$MIMI_PY" "$MIMI_APP/Contents/Resources/tools.py" --home "$MIMI_HOME" discover
"$MIMI_PY" "$MIMI_APP/Contents/Resources/tools.py" --home "$MIMI_HOME" status
"$MIMI_PY" "$MIMI_APP/Contents/Resources/tools.py" --home "$MIMI_HOME" configure --tool node=/node绝对路径 --tool pdftotext=/pdftotext绝对路径 --tool pdfinfo=/pdfinfo绝对路径
"$MIMI_PY" "$MIMI_APP/Contents/Resources/tools.py" --home "$MIMI_HOME" install-ffmpeg
"$MIMI_PY" /包绝对路径/mac/verify_tools.py --home "$MIMI_HOME" --source "$MIMI_APP/Contents/Resources/source"
```

FFmpeg 为按需安装：下载并校验固定 SHA-256 的 arm64 macOS wheel，安装到私有目录；不包含 `ffprobe`。已有 ffprobe 或浏览器工具可通过 `--tool ffprobe=/绝对路径` 或 `--tool agent-browser=/绝对路径` 注册。程序必须可执行，助手会记录版本和 SHA-256；文件变化或消失后会排除该入口，直到重新配置。其他应用缓存中的依赖可能因更新而消失。工具配置和可选二进制位于 `state` 外，不包含在状态备份中；同目录升级及回滚会保留它们，必要时需另行安装或重新注册。工具检查通过不等于物理 UI 验收。

### 本地维护与升级

应用菜单 **停止秘秘** 会停止服务；仅关闭窗口会让服务继续运行。主动停止可能中断正在运行的任务。以下命令使用默认数据目录及已安装应用；隔离环境须同时调整两个路径。应用必须包含配套维护模块，私有运行时须已安装。

```sh
MIMI_HOME="$HOME/Library/Application Support/Mimi"
MIMI_APP="$HOME/Applications/Mimi.app"
MIMI_SOURCE="$MIMI_APP/Contents/Resources/source"
MIMI_PY="$MIMI_HOME/runtime/bin/python3"
export PYTHONPATH="$MIMI_SOURCE/backend:$MIMI_SOURCE/backend/core"
export PYTHONDONTWRITEBYTECODE=1
"$MIMI_PY" -m deploy.mimi_cli.mimi_maintenance --home "$MIMI_HOME" diagnose
"$MIMI_PY" -m deploy.mimi_cli.mimi_maintenance --home "$MIMI_HOME" stop
mkdir -m 700 "$HOME/Mimi Private Backups"
"$MIMI_PY" -m deploy.mimi_cli.mimi_maintenance --home "$MIMI_HOME" backup --output "$HOME/Mimi Private Backups/before-upgrade.tar.gz"
```

每次使用新备份文件名并保护私有备份目录：归档包含配置、密钥及状态，但没有加密。备份检查实例身份、监听进程和打开的文件；服务运行、身份不明、状态包含链接或特殊文件时会拒绝。备份包含自有状态、内核及自定义内容，不包含 Python 运行时或外部工作目录，请单独备份工作目录文件。崩溃后可能留下 socket，需要 owner 排查，不要自动删除。

停止服务并验证备份后，使用 `mac/release.py prepare` 生成新包，再执行 `python3 /新包绝对路径/mac/release.py install --package /新包绝对路径 --apps "$HOME/Applications"`，不加 `--setup`。安装前会检查当前 Python 版本、直接固定依赖、已安装内核声明的依赖、pip 一致性及内核版本；不匹配时中止升级并保留数据。安装器保留旧应用，不替换数据目录或运行时。启动新版并验证；回滚时先停止服务，执行 `python3 /新包绝对路径/mac/release.py rollback --previous /保留路径/Mimi.previous-标识.app --apps "$HOME/Applications"`，保留路径由安装命令打印。回滚同样检查旧版源码的内核和依赖与现有运行时的兼容性，并保留被替换的应用。如需回滚状态，停止服务后执行：

```sh
"$MIMI_PY" -m deploy.mimi_cli.mimi_maintenance --home "$MIMI_HOME" restore --archive "$HOME/Mimi Private Backups/before-upgrade.tar.gz" --replace
```

恢复会先验证私有归档、路径类型及逐文件哈希，然后替换，并在旁边保留替换前的状态与配置。**当前仅支持恢复到原数据目录路径**；迁移到其他路径需要尚未实现的 Core 权限与 Native 路径迁移。原路径全新安装也须另行准备兼容运行时。上述命令尚未证明恢复中途被中断或所有数据库损坏情况的恢复。

跨目录及跨用户恢复不受支持。`portable-preflight` 只检查归档，不会恢复或激活数据。

安装器对可捕获的替换失败会恢复旧应用；若进程或机器恰好在目录重命名之间中断，尚无自动事务日志，应保留并检查 `Mimi.previous-…` 和数据目录后手动恢复。恢复状态的异常回滚不等于断电恢复已验证。
