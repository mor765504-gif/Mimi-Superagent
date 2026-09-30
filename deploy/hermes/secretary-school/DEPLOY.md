# 「准备读博的秘秘」上线准备（P56-PREP）

准备基线：`e949810`。用户给定的生产基线为 Core v14 release `513d8b4f4861-mimi`，日期 2026-09-30；本包没有连接生产验证。P9 的部署步骤 1 已有记录，P5/P6 未上线，见 [P9-DELIVERY](../../../docs/plans/2026-09-29-mimi-upgrade/P9-DELIVERY.md)。本包只准备配置、只读预检和操作说明。

**当前不能启动为可用学习窗口。** `school_ingress` 没有 `plugin.yaml`/native `register`；默认 stdio MCP 没有可信 turn/key 和 P2 runner；Core 的默认启动没有 P6 `release_factory`；人物构建器不接受 `school`。这些是代码集成缺口，用户填凭据不能解决。本包范围禁止修改这些业务接线。后续集成包补齐并做真实验证前，保持 `platforms.feishu.enabled=false`，不启用 service/timer。

## 用户只需做这四步

1. 打开 [Lark 开发者后台](https://open.larksuite.com/app)，新建企业自建应用，名称「准备读博的秘秘」，添加 **Bot/机器人** 能力。不要用群里的自定义 webhook 机器人，不复用其他秘秘应用。
2. 在 Permissions & Scopes 中添加下面的单聊权限；Events & Callbacks 选择 **使用长连接接收事件**，添加 `im.message.receive_v1`（应用身份）。不用填公网回调 URL。创建版本并发布/安装到自己的租户，可用范围仅自己；管理员审核若尚未通过，不能算发布完成。
3. 在 Credentials & Basic Info 找到 App ID/App Secret。仅把变量 `FEISHU_APP_ID`、`FEISHU_APP_SECRET` 填入总控预先创建的私有文件 `/var/lib/assisthub-school/hermes/.env`，或告知已有安全凭据文件路径。不要把值贴到聊天、Git、命令行参数或截图。聊天模型和 P2 若需现有 OpenRouter 凭据，由用户在下表对应私有文件填 `OPENROUTER_API_KEY`，不复制其他 profile 的整个 `.env`。
4. 告知总控“应用已发布、凭据文件已填”。后续获准启动身份采集/可信入口后，在新应用的**单聊**发一条普通消息用于绑定；上传一份自己有权使用的可提取文本 PDF/EPUB，再明确说「把这本书给你学：……」。总控先验证普通消息/仅上传不会学习，再验证显式授权。启动前发的消息不作为当前学习授权。

## Lark 权限、事件清单

以下是仅自己单聊、收教材和文字回复的准备清单。控制台具体权限依赖以新应用的已发布版本为准；预检不访问 Lark，也不能证明权限已获批。

| 权限或事件 | 用途 / 是否开通 |
|---|---|
| `im:message.p2p_msg:readonly` | 必开：接收用户发给机器人的单聊消息 |
| `im:message:send_as_bot` | 必开：机器人回复单聊 |
| `im:message:readonly` | 必开：获取消息及消息中上传的资源；若安装版 adapter/API 要求 `im:message`，按控制台等价权限改用它，不默认同时申请宽权限 |
| `im:resource` | 必开：消息文件/图片资源传输，教材上传读取 |
| `im:chat:readonly` | 必开：安装版 Hermes 获取聊天元数据；若实际 API 要求 `im:chat`，验证后再补 |
| `im.message.receive_v1` | 必订阅：单聊文本和文件事件；应用身份，长连接 |
| `im:message:update`、`cardkit:card:write`、`card.action.trigger` | 条件项：后续集成真实交互卡、流式卡片或 P6 批准卡时再开；scope/event 本身不实现批准。首期 P6 不存在公开批准 MCP 工具 |
| `im:message.reactions:write_only` / `im:message.reactions:readonly` 和 reaction 事件 | 不需要：准备配置 `FEISHU_REACTIONS=false`；不把 reaction 当授权 |
| 群消息、通讯录、云盘/文档、日历、会议权限与事件 | 首期不开：群策略 disabled，教材来自当前单聊上传，不扫描云盘 |

官方入口：[接收消息](https://open.larksuite.com/document/server-docs/im-v1/message/events/receive)、[发送消息](https://open.larksuite.com/document/server-docs/im-v1/message/create)。网页是动态文档，本次抓取未返回正文；权限名称另与本机 Hermes Feishu 文档/API 调用核对，仍需上线时在控制台核查已生效的权限。不要用“预检 PASS”代替平台授权验收。

## 变量和配置放在哪里

Hermes profile 的操作名建议 `school`，独立 `HERMES_HOME=/var/lib/assisthub-school/hermes`；**内部学习 scope/profile 固定为 `secretary-school`**，不能把 Core 的 scope 改成 `school`。不要放进既有 Hermes 根的 `profiles/`，不要加入五窗口共享 multiplexer；隔离 OS UID 是硬要求。

| 文件 | 变量 / 配置 | 谁填写与核对 |
|---|---|---|
| `/var/lib/assisthub-school/hermes/.env`（0600，school 用户所有） | `FEISHU_APP_ID`、`FEISHU_APP_SECRET`、`OPENROUTER_API_KEY` | 用户提供；分别是新 Lark 应用与聊天模型凭据 |
| 同上 | `FEISHU_DOMAIN=lark`、`FEISHU_CONNECTION_MODE=websocket`、`FEISHU_GROUP_POLICY=disabled`、`FEISHU_REACTIONS=false`、`FEISHU_ALLOW_BOTS=none` | 总控保留安全默认值 |
| 同上 | `FEISHU_ALLOWED_USERS`、`SCHOOL_OWNER_ID` | 总控从新应用认证单聊事件提取同一个 sender `open_id`；只允许本人一项 |
| 同上 | `FEISHU_HOME_CHANNEL`、`SCHOOL_CHAT_ID` | 总控从同一事件提取同一个 p2p `chat_id`；不沿用 frugal/main 的绑定 |
| 同上 | `HOME`、`HERMES_HOME`、`ASSISTHUB_CORE_SOCKET`、`PYTHONDONTWRITEBYTECODE` | 总控使用 [.env.example](.env.example) 的独立路径 |
| 同上 | `SCHOOL_PUBLISH_ROOT`、`SCHOOL_PUBLISHER_USER`、`HERMES_SOURCE_ROOT` | **部署/预检声明**，不是业务自动读取配置；前两项另由可信宿主显式构造 publisher，最后一项填已安装 Hermes 的源码根以检查布局 |
| `/etc/assisthub-core/core.env`（保留原内容） | `SCHOOL_OWNER_ID`、`SCHOOL_CHAT_ID`、`ASSISTHUB_CORE_HOST_SOCKET` | 总控追加 [core.env.example](core.env.example) 片段；Core 与可信宿主使用；变更需获准维护窗口 |
| `/etc/assisthub-core/luna.env`（0600） | `LUNA_PROVIDER`、`LUNA_MODEL`、`LUNA_REASONING_EFFORT`、`OPENROUTER_API_KEY` | 用户填 key，总控为可信 P2 执行宿主加载 [luna.env.example](luna.env.example)；默认 MCP 不因这些变量自动获得 runner |
| `/var/lib/assisthub-school/hermes/config.yaml` | [config.sample.yaml](config.sample.yaml) | 无密钥模板；仅允许五个 school tools，飞书仍 disabled，关闭自动学习与记忆写入 |

`FEISHU_ENCRYPT_KEY`、`FEISHU_VERIFICATION_TOKEN` 为改用 webhook 才需重新设计/核验的变量，本方案不开放 webhook。不要设置静态 `SCHOOL_REQUEST_KEY` 或 turn/message ID；默认 CLI 不读这些，也不能跨请求授权。不要把 `ASSISTHUB_CORE_HOST_SOCKET` 放在 school `.env` 或 MCP `env`。`HERMES_SOURCE_ROOT` 也是本地 native slash 测试使用的源码位置，不是运行时凭据。

## 总控的准备命令（后续获准部署时执行，本包未执行）

以下命令在目标 Linux 主机的可信运维终端执行。先以实际已审查的准备包 release 路径设置 `SCHOOL_PREP_SOURCE`；它必须包含本包文件。不要假定生产 current 已含本包，不移动现有 Lean current，不另起 Core/SQLite writer。

```sh
set -eu
test -n "${SCHOOL_PREP_SOURCE:-}"
test -f "$SCHOOL_PREP_SOURCE/deploy/hermes/secretary-school/DEPLOY.md"
# 若账号已经存在，先核查其 UID/HOME/组，不覆盖已有账号。
id assisthub-school >/dev/null 2>&1 || useradd --system --create-home \
  --home-dir /var/lib/assisthub-school --shell /usr/sbin/nologin assisthub-school
install -d -o assisthub-school -g assisthub-school -m 0700 \
  /var/lib/assisthub-school /var/lib/assisthub-school/hermes
test ! -e /var/lib/assisthub-school/hermes/.env
test ! -e /var/lib/assisthub-school/hermes/config.yaml
install -o assisthub-school -g assisthub-school -m 0600 \
  "$SCHOOL_PREP_SOURCE/deploy/hermes/secretary-school/.env.example" \
  /var/lib/assisthub-school/hermes/.env
install -o assisthub-school -g assisthub-school -m 0600 \
  "$SCHOOL_PREP_SOURCE/deploy/hermes/secretary-school/config.sample.yaml" \
  /var/lib/assisthub-school/hermes/config.yaml
install -o assisthub-school -g assisthub-school -m 0600 \
  "$SCHOOL_PREP_SOURCE/deploy/hermes/secretary-school/ROLE.md" \
  /var/lib/assisthub-school/hermes/ROLE.md
# 只安装已审查的 Hermes 运行时和 reader 依赖；不要临时拉未固定版本。
test -x /opt/assisthub-school/venv/bin/python
install -d -o assisthub-core -g assisthub-core -m 0755 /opt/assisthub-school-skills
```

若文件存在，停止上面的首次准备命令；在 root-only（0700）的新备份目录保留 `.env/config.yaml/ROLE.md` 和原 unit/drop-in 再做人工差异合并，不覆盖凭据或会话。用户只填秘密，owner/chat 需认证采集：后续集成包应提供**不开模型、禁工具、不会自动回复**的身份采集入口，允许在未绑定时获取新应用事件，完成后立即停用；当前基线没有此命令，不启动宽开放网关来采集身份。

预检用获准准备包的解释器，从仓库根执行（不需要业务 Core import）：

```sh
python3 -B -m adapters.secretary_school.preflight \
  /var/lib/assisthub-school/hermes \
  --protected-root /var/lib/assisthub-core
# 追加 --protected-root 指向每个既有 Hermes profile 的真实目录；
# 先核对目录清单，不复用未经观察的历史路径。
```

脚本默认读取 `config.yaml`、`.env` 和目录元数据；可用 `--env-file PATH` 指定私有 env，`--protected-root PATH` 可重复。必须显式列出其他 profile/Core 数据保护目录，未传则该项 MISSING；只传正式发布根也不够。脚本不 source、不修改、不启动进程、不连接网络或 socket。使用 `-B` 防止 Python 导入写 bytecode。仅输出固定检查名和 `PASS/MISSING`，不打印 App ID、secret、owner、chat、任意配置值；出错也不打印私有路径/traceback。退出码 0 为全项通过、1 为存在缺失/不安全/输入错误；本基线固定六个运行时缺口，正常准备检查仍退出 1。

## 挂载与启动门槛

| 项目 | 准备要求与真正生效条件 |
|---|---|
| 聊天模型 | school 自己的 OpenRouter 配置/凭据，使用 P9 记录的 DeepSeek 模型；网络、配额与 Hermes 的 provider/data-collection 策略在部署时核验，不因模板宣称已可调用 |
| MCP | 专用解释器 `/opt/assisthub-school/venv/bin/python`，`-m adapters.secretary_school.mcp_server`；显式 PYTHONPATH 指同一 v14 release 的 root/core，只有 worker socket；公开只列 enroll/study/progress/query/manage 五工具 |
| native 插件 | `plugins/mimi_tavern` 与 `plugins/school_ingress` 只能由总控挂到受保护的已审查代码；模板选 native 安装，需 `plugin.yaml` 与 `register`。config enabled 不等于 PluginManager 实际加载。当前 school_ingress 缺 native 接口，mimi_tavern 构建源也无 native manifest；按安装版 ContextEngine 发现方式补齐并实际核验，不仅加文件伪装加载 |
| 人物 | `card.json` 唯一人物源只读；生成 school 专用 `SOUL.md`、`persona/bundle.json`、`persona_manifest.json` 并核对 profile 映射。当前 `build.py` 和 `deploy_persona.sh` 拒绝 school，须后续包扩展；不能复制 frugal bundle 假装绑定成功 |
| 可信上传/turn | 下载当前认证事件上传，reader 校验 PDF/EPUB、实际 hash/locator 后通过 PrivilegedSchoolCore 注册；在该请求全部工具调用期间 `TrustedSchoolIngress.turn` 包裹 bridge，注入 `enrollment_key`。跨 stdio 进程需认证 IPC，ContextVar 不会自动跨进程 |
| P2 | 可信宿主显式构造 `make_execution_port(context=ExecutionContext(...), submit_usage=..., spool_dir=...)` 并传给 `build_bridge(runner=...)`；scope/cancel/预算/usage 与当前授权绑定，缺依赖在 claim 前拒绝 |
| P6 | 在既有 Core 的同一 Store 中注入 release_factory、source records、scenario harness、ConfirmationPort、LocalPublisher、DiscoveryPort。批准必须绑定展示的版本/内容 hash/目标 profile，模型文字不能批准；默认 server 没有 factory |
| skills | school 保持 `external_dirs=[]`、无 create_dir、无 skill_manage；不把 `skills.example` 挂载到任何生产 profile。受批准的目标窗口只读发现当前已发布版本；具体 DiscoveryPort/reload 实现未接，不猜 Hermes 的递归发现行为 |
| 指令旁路 | DM/group sentinel 管理名单非空，本人不当 admin，仅 help/whoami/new/stop；普通与 busy dispatch 均验证 learn/refine/skills/reload-skills/terminal/curator 拒绝。不能为了授权 `/school` 放宽 slash gate，显式自然语言入口须由可信集成识别 |

预检的 PASS 只说明对应**本地静态准备项**满足：env 存在/字面语法、0700 profile/0600 文件、owner/chat 声明一致、目录 mode/属主隔离、网关旁路开关、MCP 启动路径/五工具/PYTHONPATH、插件布局、无 skill 写旁路、Hermes/pypdf 布局。依赖只查文件布局，不执行解释器/插件来验证 import，JSON 配置无需 PyYAML，普通 YAML 缺库会报 MISSING。人物产物内容、Lark 生效权限、Core 实际 bindings、host 认证、P2/P6 装配与 native gateway 等均需运行时验收；当前固定六项 `runtime.*` MISSING，并以非零退出。它们是本包基线已知缺口，后续接线实现须同步更新预检并验证，不是动态健康检查。即使将文件填满，也不能通过伪造“ready=true”绕过。

后续总控在自己的集成包提供完整启动 unit。运行时须有 `User=assisthub-school`、独立 HOME/HERMES_HOME、UMask=0077、`NoNewPrivileges=true`、对其他 profile/Core DB/正式 skills 的不可写且不可读敏感目录隔离；可写仅 school 会话/上传/私有 spool。禁止追加到共享五窗口网关。

安装与验证 unit 之后才执行以下启动命令；**当前不得执行**：

```sh
systemd-analyze verify /etc/systemd/system/assisthub-school.service
systemctl daemon-reload
systemctl start assisthub-school.service
systemctl is-active assisthub-school.service
```

unit 的 ExecStart 必须指向后续包已验证的可信集成入口；直接 `hermes gateway run` 加现有 stdio CLI 尚不能学习。正式启用前另把 school config 的 feishu.enabled 改 true，在实际 unit 配置和 UID 下重验工具、权限、隐私；预检不修改此开关。若 Core env/host socket/release_factory 需调整，另获准维护窗口：留一致备份，保留 v14，修改后仅重启既有 Core，不能另开 writer。本包不授权任何这些操作。

## OS/发布目录隔离

- school UID 非 root，且不同于 Core/publisher/现有 Hermes 用户；session/memory/persona state/临时文件都在独立 HOME。不要加入宽 `assisthub-core` 组：它可能同时授予数据库与 blob 目录权限。
- worker socket 是 0660：需独立组或**仅对运行目录 traversal 和 worker socket 的 ACL**；socket 重建时 ACL 要可靠重施加。host socket 0600 只给 Core 同 UID 的可信宿主；school 不可读写。工作 socket 本身是可信服务 IPC，不是 profile 权限边界：后续可信 proxy/宿主还需阻止 school 选择别的 scope/通用 worker ops，不能只依赖模型 allowlist。
- publisher 可放在 Core 同 UID 的受信执行上下文，持有正式 root `/opt/assisthub-school-skills`。LocalPublisher 要求 root 由自己的 euid 所有、school_uid 不为 0/自己；从 root 到 `/` 的全部祖先都是实目录、无软链、非 school 所有、无 group/other 写位（仅 sticky 系统祖先例外）。发布根为 0755、版本目录 0555、文件 0444；school 的 ACL 也必须无写权限。
- 目录由宿主选择，不能让候选给出路径。正式布局 `<root>/<target-profile>/<skill-id>/versions/<version>/{SKILL.md,manifest.json,provenance.json,references/}`，`current -> versions/<version>` 原子切换；target-profile 显式 allowlist，不自动发布到所有窗口。先验证本地同名 skill 不 shadow，再对目标 Hermes 实际 discovery/reload 回读版本与 hash。
- POSIX mode/ownership 静态检查不能证明 ACL、SELinux/AppArmor、unit sandbox 或 socket 操作隔离。部署用实际 school UID 验证：不能打开其他 profile、host socket、Core DB，不能写正式 skills；publisher 能发布，目标 profile 只能读取。不要用 root 成功读取来证明 school 权限。

## 上线验收与回滚

真实验收顺序：普通聊天/仅上传不 enroll → 错用户/错 chat/错 profile 拒绝 → 新上传 + 显式授权 enroll → 最多三个单元 study、真实 locator/usage → progress/query → pause/resume/revoke 后不再提交 → 重试不重复进度。P6 再验证候选、反例、真实批准绑定、发布与 Hermes 回读、来源撤回与恢复；五个既有窗口需确认仍可用。`active`、stdio tools/list 或 fixture 成功均不是手机端上线验收。

配置回滚（后续上线失败时）：

```sh
systemctl stop assisthub-school.service
systemctl disable assisthub-school.service
systemctl is-active assisthub-school.service  # 预期 inactive，命令非零属正常
```

保持 school feishu.enabled=false，恢复该 profile 的私有备份/独立插件软链和 unit。仅撤回本次新增的 Core env/drop-in 后，在获准窗口重启原 Core（仍为 v14）；保留所有原书 blob、授权、records/jobs/usage。P6 若已发布，用可信 release service 的 revoke/recover 和 DiscoveryPort 回读来回滚目标指针，别手动改 current 造成账目脱节。多目标部分切换/未知结果要 recover 后再决定，不能把 unknown 记作成功。

**不要用 v8 代码打开 v14 数据库，不恢复迁移前快照作为窗口回滚，不删学习表。** 回滚 profile 不涉及 Core schema 降级；只有独立灾难恢复决策才考虑 P9 记录的快照及迁移后写入损失。
