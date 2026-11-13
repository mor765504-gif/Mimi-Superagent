# 基本运维指南

[English](OPERATIONS.md) · **简体中文** · [功能总览](guide/OVERVIEW.zh-CN.md)

> 当前仅为候选。[已验证范围及已知限制](PUBLICATION.md#current-candidate-and-known-limitations--当前候选与已知限制)：最终组合源码和软件包尚未冻结及验收。以下是当前准备工具的用法，不代表已有下载包或生产部署。

秘秘自己启动固定 Hermes 内核、Core 和本地工作区，不需要另运 Hermes 服务或配置 host factory。以下主路径面向 Mac arm64 准备包。维护命令按需执行，不安装永久运行的维护程序。

## macOS 秘秘准备版

统一入口为 `mac/release.py`。当前准备面向 macOS arm64；最终硬件及系统兼容性尚未验收。从源码准备包需要提供 `xcrun swiftc` 和 `codesign` 的 Apple 开发者命令行工具；审查后的源码导出不得包含 Git 元数据。包包含配套源码、应用、安装脚本和构建清单；Python 运行时及固定内核另行安装。只有外壳的应用或 ZIP 不是完整安装。最终构建必须使用 已审查脱敏导出，不使用私有准备副本。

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

### 首次配置、登录与使用

打开安装好的 `Mimi.app`。首次启动时在设置窗口填写服务商（`openai`、`openrouter`、`anthropic`、`deepseek` 或 `google`）、该服务商的模型、API 密钥和**已经存在**的工作目录；保存后启动秘秘。应用使用私有本地身份登录 loopback 工作区，无须打开浏览器开发者工具或手输 token。断开时选择 **Start Mimi / 启动秘秘**，再选 **View > Reconnect**。在工作区发起对话、按需选择资料，查看任务进度、审批、结果与回执；批准不代表外部操作已完成。参见[功能指南](guide/OVERVIEW.zh-CN.md)及[当前验收](PUBLICATION.md#current-candidate-and-known-limitations--当前候选与已知限制)。

通过 **Configure Mimi / 配置秘秘**修改设置，密钥留空则保留原值；选择 **Restart Mimi / 重新启动秘秘**使修改生效，运行中任务可能中断。安装依赖需要网络；固定内核也需要网络，除非使用支持的本地内核归档选项；模型调用、搜索和其他在线服务需要各自的网络及凭据。离线状态不代表模型或在线功能可用。选用的资料可能发送给所配置服务；零访问推理尚未实现或证明。

### 故障诊断

- 安装不完整：检查 Python 3.11–3.13、pip、网络和包校验；通过应用的 **Logs** 菜单查看私有日志。保留不完整目录供诊断，在新目录重试。
- 配置被拒：选择列出的服务商，填写实际模型与密钥，并选择已存在的工作目录。修改保存后需重启。
- 工作区断开或登录失败：选择 **Start Mimi** 和 **View > Reconnect**，执行下方 `diagnose` 并查看日志；不要删除所有权标记或 socket 强行恢复。
- 工具缺失或功能不可用：查看 **Tools**，按下方说明配置对应程序并重启，检查功能本身的结果。服务就绪或工具探测成功不代表 provider 或外部操作成功。
- 恢复被拒：停止所属服务，核对归档并使用原目录；不支持跨目录迁移。保留现有状态及日志排查。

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

## 命令行 Web 入口

使用已审查的配套源码导出绝对路径和**未使用**的私有目录。需要 Python 3.11–3.13、venv、pip，以及下载 Python 依赖与固定内核的网络。将下方两个 `/absolute/...` 参数换成实际路径。`setup_runtime.sh` 创建私有运行时、下载并校验固定内核，再调用秘秘自有 harness 的 setup；它拒绝覆盖已有状态。所选源码须与运行时匹配并保持在原位置。运行期间终端保持前台。

```sh
export MIMI_SOURCE="/absolute/path/to/reviewed-export"
export MIMI_HOME="$HOME/Mimi-Web"
export MIMI_STATE_ROOT="$MIMI_HOME/state"
"$MIMI_SOURCE/mac/setup_runtime.sh" "$MIMI_SOURCE" "" /absolute/path/to/python3.13
export PYTHONPATH="$MIMI_SOURCE/backend:$MIMI_SOURCE/backend/core"
"$MIMI_HOME/runtime/bin/python3" -m deploy.mimi_cli.mimi_harness status --state-root "$MIMI_STATE_ROOT" --frontend-root "$MIMI_SOURCE/frontend" --config "$MIMI_HOME/config.json"
"$MIMI_HOME/runtime/bin/python3" -m deploy.mimi_cli.mimi_harness start --state-root "$MIMI_STATE_ROOT" --frontend-root "$MIMI_SOURCE/frontend" --config "$MIMI_HOME/config.json" --port 18260
```

打开终端打印的 loopback 设置地址。用 `cat "$MIMI_STATE_ROOT/authority/local-password"` **私下**查看生成的密码，在设置页面输入，再填写服务商（`openai`、`openrouter`、`anthropic`、`deepseek` 或 `google`）、模型、API 密钥及已存在工作目录的绝对路径。保存后在运行终端按 **Ctrl+C**，再次执行上面的 `start` 命令。在打印的运行地址后加 `/login`，使用同一本地密码登录，应用会建立会话。停止时在该终端按 **Ctrl+C**。不要分享密码或将密码输入浏览器开发者工具。`status` 只报告配置，不代表运行时或 provider 健康。Mac 应用安装使用其菜单和下方维护说明；不要在同一目录启动第二个实例。

当前源码候选包含一个未固定版本的运行依赖，Mac 包安装器的严格兼容性检查会拒绝它；此打包问题仍待最终包修复。命令行和最终软件包流程均须在最终源码上验收。

## 可选本地语音转录

当前候选在配置后可使用本地 Whisper 模型：首次转录时延迟加载，以 CPU int8 和 local-only 模式运行，推理时不会下载模型。目前执行器接受完整 WAV 输入。缺少模型、四个文件或运行依赖（`faster-whisper==1.1.1`、`av==14.2.0`、`lxml`）时，本地 ASR 不可用。它与在线对话服务商配置分开。

停止秘秘后，以下命令使用 [Hugging Face 下载 API](https://huggingface.co/docs/huggingface_hub/en/guides/download) 获取[已测试版本的 Systran 官方模型](https://huggingface.co/Systran/faster-whisper-small/tree/536b0662742c02347bc0e980a01041f333bce120)。单独下载模型需要网络和磁盘空间。Mac 安装须先执行注释中的 `export` 命令；Web 安装沿用上面设置的目录。下载器使用独立环境，不修改秘秘运行时依赖。

```sh
# Mac: export MIMI_HOME="$HOME/Library/Application Support/Mimi"
# Web: use the MIMI_HOME chosen for the command-line setup above.
export MIMI_STATE_ROOT="$MIMI_HOME/state"
export MIMI_ASR_MODEL="$MIMI_HOME/models/faster-whisper-small-536b"
python3 -m venv "$MIMI_HOME/model-downloader"
"$MIMI_HOME/model-downloader/bin/python" -m pip install huggingface-hub==0.36.2
"$MIMI_HOME/model-downloader/bin/python" - <<'PYMODEL'
import hashlib, json, os
from pathlib import Path
from huggingface_hub import snapshot_download

model = Path(os.environ['MIMI_ASR_MODEL']).resolve()
snapshot_download('Systran/faster-whisper-small',
    revision='536b0662742c02347bc0e980a01041f333bce120',
    local_dir=str(model), token=False,
    allow_patterns=['model.bin', 'config.json', 'tokenizer.json', 'vocabulary.txt'])
for name in ('model.bin', 'config.json', 'tokenizer.json', 'vocabulary.txt'):
    if not (model / name).is_file():
        raise SystemExit('Missing model file: ' + name)
h = hashlib.sha256()
with (model / 'model.bin').open('rb') as f:
    for chunk in iter(lambda: f.read(1024 * 1024), b''):
        h.update(chunk)
if h.hexdigest() != '3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671':
    raise SystemExit('model.bin SHA-256 mismatch; configuration not written')
config = Path(os.environ['MIMI_STATE_ROOT']) / 'asr-config.json'
fd = os.open(config, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, 'w') as f:
    json.dump({'version': 1, 'model_path': str(model)}, f)
    f.write('\n')
print('Model verified and ASR configuration created.')
PYMODEL
```

脚本校验 `model.bin` 的 SHA-256 和 `config.json`、`tokenizer.json`、`vocabulary.txt` 是否存在，然后创建私有 `state/asr-config.json`，内容仅含版本 1 和模型目录绝对路径。已有配置时脚本拒绝覆盖；修改前先检查并保留原配置。重启秘秘以发现模型。如不可用，检查四个文件、私有配置的所有权和 `0600` 权限、运行时依赖及日志。模型和下载器不在 `state` 中，不包含在状态备份内；请单独备份或重新下载模型。最终软件包的 ASR 验收仍待完成。


### 可选的本地执行与拉取请求监控

工作坊中的“配额与用量”打开 native 执行观测和限定范围的 Core 用量。提供方额度与费用保持未知；已占资源和配置容量是观测值，不保证新任务可准入。仅在本机应向指定当前秘秘身份/配置公开汇总执行计数时启用。

在秘秘私有目录的 `state/monitor-config.json` 写入且仅写入 `{"version":1,"scope":["PRINCIPAL","PROFILE"],"repo":"OWNER/REPOSITORY","pull":12}`，将身份、配置和目标替换为实际当前值。已有私有 `state/workshop-config.json` 的 `repo_id` 须与该 `OWNER/REPOSITORY` 相同，其余设置保留。两份文件必须由运行用户拥有，权限为 `0600`。缺少监控配置时保持未配置；身份或项目不符会拒绝启动。修改前保留旧文件，修改后显式重启；移除监控配置并重启可关闭此可选绑定。

GitHub 刷新需要可信宿主已有认证的 `gh`，仅读取指定拉取请求。 Finder 启动前，通过已安装的 `tools.py --home "$MIMI_HOME" configure --tool gh=/gh/绝对路径` 注册后重启；应用使用经过验证的私有工具槽，不依赖终端 PATH。原有当前任务、会话和 Git candidate 接受校验仍生效；读取状态及刷新不要求配置交付目标，不执行合并、推送或外部交付。观测带时间戳，需显式刷新，不代表 CI 成功。凭据留在宿主现有认证存储中。
