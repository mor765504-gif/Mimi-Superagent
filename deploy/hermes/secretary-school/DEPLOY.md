# P5/P6 学习窗口部署与验收

P56-WIRE 提供显式运行时装配；模板不表示已部署或手机端验收。

总控已确认 `/etc/assisthub-core/school-lark.env` 的两个 Lark 变量齐全，并负责安装独立 school UID、运行目录及共享 Hermes 副本。部署清单仍需核对 OS 用户/profile、owner/chat、turn key、runtime.json、P2/spool、正式 P6 target/scenario consumer、unit/ACL 与 persona 安装，不能称仅差凭据或重启。本包不连接生产、不调用真实模型/Lark/邮箱 API。现有 Lark 凭据不复制、不重写；其余新秘密由用户提供，部署/重启仍需总控另行授权。

## 路径与身份

- school 独立 OS 用户 `assisthub-school`，独立 `HOME=/var/lib/assisthub-school`。
- `HERMES_HOME=/var/lib/assisthub-school/.hermes/profiles/school`。Hermes native profile 为 **school**；入口固定归一为 Core scope **secretary-school**。不能使用旧 `/var/lib/assisthub-school/hermes`，其 native profile 是 custom。
- 唯一 Core writer 仍是 `assisthub-core.service`。新 [Core 模板](../../systemd/assisthub-school-core.service)是安装为其 drop-in 的片段，**不得启用第二个 assisthub-school-core writer**。
- school 仅能访问 `/run/assisthub-school-broker/school-broker.sock`；原 worker/host sockets、Core DB、其它窗口目录全部保持不可访问。不得将 school 加入 Core 组。
- publisher、usage spool、provider 配置与 Core 使用同 UID。P6 factory 由现有 CoreServer 的 `release_factory(store)` seam 创建，服务验证同一个 Store；不另开 SQLite。

## 总控准备清单（本包未执行）

1. 核对真实 Core DB/blob/socket、所有现有 profile、当前 scopes 和回滚依赖；保留一致备份。下述样例路径必须替换成实际路径，不能据历史快照猜测。
2. 创建 school 独立非 root 用户，HOME/profile 0700，`.env/config.yaml/ROLE.md` 0600。保护其它窗口/Core 数据，不覆盖已有私有文件。
3. 从 [`.env.example`](.env.example)、[config.sample.yaml](config.sample.yaml)、[runtime.sample.json](runtime.sample.json)准备配置。runtime.json 属 Core UID、无 group/other 位；school 只能声明其路径供**操作员**预检，不可读该文件。
4. school unit 由 systemd manager 从现成 `/etc/assisthub-core/school-lark.env` 注入 App ID/secret，该行位于 profile `.env` 行之后。school UID 不读取该文件，也不给 `/etc/assisthub-core` ACL；profile `.env` 不再放同名占位符。独立聊天 OpenRouter key 仍由用户配置。用户生成 **32 原始字节** turn key；总控安装两份相同字节：school UID 的 profile/turn.key、Core UID 的 `/etc/assisthub-school/turn.key`，均严格 0600。不把真实值写入仓库/日志/命令行参数。
5. 优先显式引用已存在的 `/etc/assisthub-core/luna.env`（[luna.env.example](luna.env.example)只说明所需变量），核对 Core UID 所有、0600；学校 MCP 不继承该文件。显式 `LUNA_MODEL` 和 OpenRouter key 缺失时 P2 不 claim，不用聊天模型替代。
6. owner/chat 由认证事件核验后，把同一值填入 gateway `.env`、MCP `env` 和 runtime.json。FEISHU_ALLOWED_USERS 必须仅 owner、HOME_CHANNEL 必须同 chat，group disabled、bots none。本包没有未绑定的宽开放身份采集入口。
7. 同一已审查 release root 必须出现在两 unit 与 MCP 的 PYTHONPATH（root 和 root/core），runtime `source_root` 指向它；wrapper 校验实际导入目录一致。不得检查一套源码却启动另一套。
8. school native plugin 安装/挂载到 profile/plugins/school_ingress，必须含 register 和 plugin.yaml，并实际检查 PluginManager 加载。现有 `mimi_tavern` 使用安装版支持的 ContextEngine 发现方式；本包不修改其它插件或假造其 native manifest。
9. [persona/build.py](../persona/build.py)现在接受 `--profiles school`；[persona/deploy_persona.sh](../persona/deploy_persona.sh)允许显式 school。school overlay 复用唯一 card 的核心字段，include_entry_ids 空，避免改变原卡显式绑定其它窗口的 entry/example。安装 SOUL/bundle/manifest 到独立 profile，核对 profile_id=school。
10. 为正式 P6 targets 核对真实 Hermes home、工具 capabilities、已审查 scenario executable（见下节）。正式根由 Core UID 所有且所有祖先不可被 school 改写；先不挂 skills.example。

准备后的预检（以能读取 Core-owned 配置/两份 key 的操作员身份，不以 school 身份）：

```sh
python3 -B -m adapters.secretary_school.preflight \
  /var/lib/assisthub-school/.hermes/profiles/school \
  --lark-env-file /etc/assisthub-core/school-lark.env \
  --protected-root /var/lib/assisthub-core
# 每个既有 Hermes profile 根另加一个 --protected-root。
```

预检不 import/执行插件或解释器、不 source env、不连接 Core/socket/network；输出固定 PASS/MISSING，不打印值。六项 runtime 检查动态核对明确选择的 module、真实挂载源码、Core runtime.json、同值 key/0600/运行 UID、provider/spool、target discovery config、scenario executable、school persona mapping 和两 unit/ACL 的拼接。缺失、错路径/owner/module/配置仍 MISSING，不接受 ready 标记。

**PASS 是静态装配证据**，不证明解释器 imports、actual UID ACL、Lark admission、PluginManager 已运行、scenario consumer 有效、target 热缓存已失效或任何生产健康。普通准备项仍检查 `.env`、保护根、slash policy/五工具、pypdf 等。模板 placeholder 未填时预检必须非零。

## 原生入口与认证 IPC

[school_ingress](../plugins/school_ingress/__init__.py)的 pre_gateway hook 在 Hermes native auth **之前**执行，是额外固定 owner/chat/profile 检查；之后仍必须通过 native admission。拒绝 internal、错误用户/chat/profile、无当前 message id。配置仅允许五项学习 MCP 工具，slash 只放行 help/whoami/new/stop，不能以放宽 slash 来授权 `/school`。

P6 命令只在已绑定 session 的 pre_llm_call 执行，单事件先 claim 再调用 broker；重复/并发 hook 不重发，未知响应不自动重试，冲突事件拒绝。该进程内 claim 不等于跨 gateway 重启 exactly-once。

入口只从**当前 native event.media_urls**取唯一 PDF/EPUB 上传，最多 4 MiB，签名原始字节；不接受模型路径/URL/旧会话附件。只上传和普通聊天不 enroll；显式 `把这本书给你学：目标` 才能登记授权。超过 4 MiB 的书暂不经此 inline 桥，需要总控未来接资源分块公开接口，不能放宽 Core 的 8 MiB line cap。

pre_tool 从真实 `gateway.session_context` 已绑定 ContextVars 读取身份，不用 get_session_env 的 ambient fallback；绑定配置使用 Hermes get_secret，单 profile 可读取独立 unit 环境，multiplex 拒绝。只接受裸学习工具名或实际 `mcp_prefixed_tool_name('secretary-school', name)`，其它服务器同名后缀拒绝。

签名凭据包含当前 owner/chat/internal profile/message/text/upload、具体工具及参数 hash、nonce、签发和 300 秒到期。`_school_turn` 由 hook 注入，不在模型 schema 中。新 stdio module 是 `adapters.secretary_school.mcp_runtime`，先校验再发 broker，broker 再校验并单次消费 nonce、核对 peer UID。broker 无通用 Core operation/scope/SQL/host path 接口。旧 mcp_server CLI 仍保持无 runner/无 grant 的 fail-closed 兼容行为。

native `/stop` 使用 [patch_hermes_school_stop.py](../patch_hermes_school_stop.py) 的单点补丁：在 `_handle_message` 取得 native admission 返回值后、busy/idle 命令消费前，对 school 的原文 `/stop` 再核对 `allow_gateway_control` 和原有 slash access，调用现有 `pre_command`。插件只接受该可信调用提供的当前 event + literal admission 标志；核对固定身份、已登记消息及原文，先 claim，再签名调用 broker cancel。普通 idle observer 无可信 event 不再取消。重复/并发事件及丢响应不重发；broker timeout 2 秒、整段 observer 最多等待 2.5 秒，失败保持 unknown，Hermes native stop 继续。未认证、错身份/internal/无 control/禁止 slash 的事件不取消。补丁脚本拒绝源锚点漂移/半补丁，支持幂等安装；不新增通用 hook 框架。

已用总控提供的**精确生产 `run_inbound.py` 只读副本**，编译其九个真实 pipeline 方法执行 busy/idle/admission 路径，再经插件→真实本机 AF_UNIX broker 验证取消。周边 gateway 服务/native stop handler 是隔离 fixture；没有运行生产 gateway 或真实 Lark。安装后仍需实机验证 busy/idle 各一次，不能将离线结果当生产验收。

操作员安装（对实际 school 使用的受保护共享源码副本执行；生产原路径 `/home/hermes/.hermes/hermes-agent` 不被本包自动修改）：

```sh
# /opt/hermes-agent 是总控准备的共享运行副本；先备份该副本的 run_inbound.py。
/usr/bin/python3 -B /opt/assisthub-lean/current/deploy/hermes/patch_hermes_school_stop.py /opt/hermes-agent --check
/usr/bin/python3 -B /opt/assisthub-lean/current/deploy/hermes/patch_hermes_school_stop.py /opt/hermes-agent
/usr/bin/python3 -B /opt/assisthub-lean/current/deploy/hermes/patch_hermes_school_stop.py /opt/hermes-agent --check
```

补丁当前 marker 为 `assisthub-native-stop-v2`，同时覆盖固定 school/default，支持从完整 school v1 幂等升级。default 的单一活动事件取消接线见 [default_ingress README](../plugins/default_ingress/README.md)。主窗口实际运行源码也必须安装 v2；仅更新 school 共享副本不接通主窗口。

同时安装本包 school_ingress 的 `__init__.py` **和含 pre_command 的 plugin.yaml**，school unit/解释器/runtime Hermes discovery 必须指向同一审查过的共享副本。源码目录对 school UID 只读；确认 PluginManager 实际注册四个 hooks。源码锚点拒绝时不得继续启用该取消路径，保留失败输出交主控核对版本。回滚使用该共享副本的原始源码备份并恢复旧插件，停止 school；不触碰其它窗口源代码。

pause/revoke 仍取消该 enrollment 的运行，Core lease/grant fencing 拒绝晚到提交。已提交的 provider 请求仍计费；P2 UsageSink 先写私有 spool、Core.record_usage 去重，启动时 replay。两个共享执行 slots、每次 study 最多三单元；技能候选最多三个已读记录、64 KiB 序列化输入，超限不发模型。broker 非 daemon handler 在 Core Store.close 之前全部结束；systemd 禁止超时后强杀 writer。

**残余风险**：同 UID 任意代码能读 school key/伪造 session/替换其可写插件配置，因此签名不构成同 UID 对抗边界。最小加固是独立 UID、隔离其它数据/host sockets、只授 broker ACL、固定 scope/操作、参数绑定、短 TTL/nonce/peer UID、无 shell/MCP 写 skill 权限。nonce 为内存状态，broker 重启后仍在有效期内的旧凭据可能再验通过；Core enrollment/发布操作已有持久 idempotency，manage 的重复版本更新不能视为 exactly-once。无权声称解决任意同 UID RCE。

## P6 候选、确认、发布与发现

三种精确自然语言 native 指令，参数来自用户当前认证消息，模型不能构造审批：

```text
生成技能候选：<enrollment_id> <指令>
准备发布技能：<skill-id> <version> <profile[,profile]>
确认发布：<action-id> <展示的完整sha256:hash>
```

前两步走真实 P2 skill_draft → 当前有效学习记录 → Core release.save/scenario 验证 → stage。stage 回执展示版本、content_hash、目标和 body_hash。确认凭据绑定 action/hash/原生精确用户文字；host 核对 action.body_hash 后 approve/execute。不向 school MCP 增加通用 P6 写工具。候选不能指定目录、篡改 provenance 或批准自己。

scenario_command 必须是**单一绝对路径、受信 UID 所有、非软链/非 group/other 可写**的可执行 consumer probe，执行三个实际 trigger/skip/stop 场景并给出可核验 evidence。宿主输出被作为 trusted harness 证据；不是接受模型 JSON 自称 observed。没有通用自然语言技能执行器能够仅根据任意候选 prose 证明这些场景。本包不提供永远成功的默认 probe；总控必须接正式目标的真实受控 scenario consumer，未接即 MISSING/unknown，不能发布。测试的 Scenarios 仅为隔离 fixture，不是生产场景验收。

正式布局：`<root>/<profile>/<skill>/versions/N` 与 `current -> versions/N`；**target 仅挂 `<root>/<profile>/view`**，其 `<skill> -> ../<skill>/current` 是扁平只读发现入口。不挂整个 profile/versions，否则旧版本可能被递归发现。SKILL.md 带 canonical name frontmatter。目标 config skills.external_dirs 声明这个 view，禁止 school 挂正式 skill 或获得 skill_manage。

HermesDiscovery 在可信 Core UID 子进程用目标真实 HERMES_HOME 的 `skills_list` + `skill_view(preprocess=False)`，核对列表、原文和 `_source_path.resolve()` 均来自当前版本，拒绝同内容异路径 shadow/歧义/disabled/unavailable/组织 header 不一致。只授目标 config、skills、plugins 的窄只读访问，使用 `deploy/systemd/assisthub-core-school-discovery.conf` 将 Core 的 `ProtectHome` 设为 `tmpfs`（空的只读 home 挂载，只 bind 上述三个输入；`true` 会将父目录遮为 000，导致窄 bind 也不可达），不授目标 `.env` 或其它私有状态读取权。探针保留原生插件发现和技能选择，禁止 dotenv 自动加载；本发布器生成的 frontmatter 不声明环境秘密，因此仅在没有任何环境/credential-file 要求时提供空 readiness snapshot，仍执行其余原生检查。声明这些要求的技能直接拒绝，不能凭空标为可用；view 的 `setup_needed` 和 `readiness_status` 也必须明确通过。它证明无独立凭据要求的已发布技能在新 consumer process 中实际被发现，不证明业务 MCP 工具在线或长期网关缓存已刷新。上线仍须在实际目标进程验工具调用、reload/readback，暂停/撤回时确认热缓存不可用。

pause/revoke 在持久状态变更前先隔离 view，与 release apply/recovery 共用执行锁；崩溃可能留下隐藏技能，不会留下本轮撤回后仍可发现的 view。revoke_source 持久标 needs_review，保留 versions/current/head/批准历史。启动恢复只将真实 revoked enrollment 永久 revoke，paused 仅隐藏；resume 对仍有效的既有批准 head 恢复同一 view并读回，不制造新版本批准。恢复检查不通过保持不可见/unknown。

## unit / ACL / 启动与回滚

[school.service](../../systemd/assisthub-school.service)仅启动独立 Hermes。Core drop-in 使用 [core_runtime.py](../../../adapters/secretary_school/core_runtime.py)，以现有 Store 创建 CoreServer、P6 factory 和 dedicated broker。追加到既有 Core 环境的 [core.env.example](core.env.example)不能覆盖其它 scopes/服务配置。

[ACL helper](../../systemd/assisthub-school-acl.sh)由原 Core unit 的 root ExecStartPost 在每次 socket 重建后，只授 broker 目录 traversal 和 socket rw，不触碰 host/worker socket/DB ACL。运行目录 Core-only 0700、socket 初始 0600，命名 ACL 生效后 mode group-mask 可能显示 0660；POSIX mode不证明 ACL 正确。安装时核对 helper受保护且可执行，合并 Core 既有 sandbox/ReadWritePaths/EnvironmentFile，不重建历史生产配置。

尚未在本机 Linux/systemd 验证安装/实际两 UID：总控上线前必须用实际 school UID 证明能连接 broker，不能读 Core DB/host/worker socket/其它窗口，不能写正式 skills；使用错误 UID连接 broker必须拒绝。systemd-analyze verify、ACL重建/失败退出、启动恢复、真实 PluginManager、手机号 owner/chat admission、模型/usage 和每个目标热进程发现，均属另行获准的部署门槛。

Core drop-in 的 `RuntimeDirectoryMode` 也影响既有 `/run/assisthub-core`，必须保留原 `0750` 以供既有 service-group 客户端 traversal；只用 `ExecStartPre` 将新增 broker 目录收紧到 `0700`，随后 ACL helper 仅授权 school。不得把两个 runtime 目录一起改为 `0700` 导致原窗口失联。

回滚停止/禁用 school.service，恢复独立 profile备份/移除新增 Core drop-in，在批准窗口重启**原唯一 Core**。保留已升级的 schema v16、学习授权/原书/notes/jobs/usage、候选/批准/发布历史。P6 用 release revoke/recover + native readback，不删版本/数据库，不降级至v8。未知/部分切换不能称成功。旧发布版本因新增 canonical frontmatter格式而重试出现immutable conflict时，保留旧文件，通过新候选版本重新批准发布，不覆写历史版本。


### 2026-10-01 default consumer 权限补充

生产 Core 使用 `UMask=0077`。发布器必须对新建且已验证的发布目录显式设置 0755；版本文件保持只读，不能以 Core 自身可读代替 Hermes 用户可读。

主 profile 的 `default_ingress` 注册 `assisthub-skills-read`，只包含原生 `skills_list` / `skill_view`。default 的 feishu toolsets 加入此项（见 `p34wire/default-p34.fragment.yaml`）；不启用包含 `skill_manage` 的完整 skills 组。重启后从实际主窗口列出并读取发布技能作为验收。

Hermes 初始化会 chmod(0700) 收紧 ACL mask。`patch_hermes_core_readonly_acl.py` 只保留默认 home/skills 上既有、独占的 Core traversal/read ACL；不给其他目录或身份新授权。先 `--check`，备份 native `hermes_constants.py` 后应用，再重启网关，核对 Core namespace 的实际原生发现及 `.env`/sessions 仍不可读。

首次应用上述补丁时，如旧mask已经归零，必须在启动Core之前恢复既有mask（default home为x、skills为rx），否则已有published head的启动可见性检查会失败。先核对named Core授权与其他class为空，再修复；补丁负责后续Hermes初始化保持，不自动新增授权。

### 2026-10-02 读博研究层：DeepSeek 前台 + Opus 深度研究委派 + OpenRouter 搜索 + 学术库

已在 hk-vps-01 现场上线并验收（CLI 与飞书网关），本节把它收回仓库。

- **按任务分模型**：窗口主模型保持 OpenRouter `deepseek/deepseek-v4-flash`（聊天、读书学技能、简单查文献；前台缓存命中实测 80–99%）。学习执行仍走 P2 runner（`LUNA_MODEL`），不变。只有深度研究交给 `delegation`：`anthropic` / `claude-opus-5-5`，`child_toolsets: [web, mcp-scholar-raw]`，`inherit_mcp_toolsets: false`，深度 1、并发 1，fallback DeepSeek。
- **识别规则**：Hermes 没有可用的按轮自动换模型（`smart_model_routing` 只是向导遗留键，运行时不读），ROLE.md 也不进 prompt。`school_ingress.pre_llm_call` 用关键词（综述、研究设计/问题/方案/空白、理论框架、方法论、选题、开题、读博、博士、套磁、导师、论证、学术写作及对应英文）识别深度研究轮，注入「先调用一次 delegate_task 交给研究助手（Opus）」的本轮路由；`/` 开头的命令和上传/学习/进度类消息不触发。实测：学习类问题只走 DeepSeek；综述请求前台 DeepSeek 2 次调用、Opus 子代理 7 次调用。
- **Opus 凭据**：Claude 订阅 OAuth，跳转式登录（本机 localhost 回调，同 Hermes client_id，`redirect_uri=http://localhost:<port>/callback`，换 token 后经 SSH 交给 VPS）。凭据必须写成 **profile 自有的 pool 行**（`hermes_cli.auth.write_credential_pool("anthropic", [PooledCredential(source="manual:hermes_pkce", ...)])`，以 `assisthub-school` 身份执行）。只写 `.anthropic_oauth.json` 不够：Hermes 仅在 `model.provider` 选中 anthropic 时才从该单例播种，`delegation.provider` 不算，委派会报 `No Anthropic credentials found`；在 profile 不拥有 anthropic pool 时 `pool.add_entry` 会转写全局 root store 而静默不落盘。写入后删掉单例文件，避免两行共用同一个一次性 refresh token。`/opt/hermes-agent/venv` 需以 root 预装 `anthropic==0.87.0`（school 用户 lazy-install 无写权限）。
- **出口**：香港直连 Anthropic 返回 403。sing-box `hermes-openai-in`（`127.0.0.1:18081`）首条规则的 `domain_suffix` 追加 `anthropic.com`、`claude.ai`、`claude.com` → `KR_TEST`；school `.env` 设 `HTTPS_PROXY`/`NO_PROXY`（见 `.env.example`）。sing-box 配置不在本仓库，改前备份、`sing-box check` 后重启；重启会短暂打断经代理的 SSH/订阅用户。
- **搜索**：插件 `deploy/hermes/plugins/openrouter_web`（复制到 profile `plugins/`），`web.search_backend: openrouter_web`。每次检索并发调用 OpenRouter `web` 插件的 `exa`、`perplexity` 引擎，按 URL 去重合并；单个引擎失败不影响另一个。`OPENROUTER_WEB_ENGINES` 可改引擎。Firecrawl 在 OpenRouter 是 BYOK，未配 key 时 500；OpenRouter `web_fetch` 不把原文返回调用方，所以 `extract_backend: exa`（Hermes 自带 keyless）。
- **学术库**：`adapters/scholar_raw/mcp_server.py`，标准库 stdio MCP，`/usr/bin/python3` 启动，工具全部 readOnly。Semantic Scholar 无 key 时常 429。
- **入口放行**：`school_ingress.pre_tool_call` 对 `web_search`、`web_extract`、`tool_describe`、`tool_search`、`delegate_task`、`mcp__scholar_raw__*` 直接放行；其他非学习工具仍拦截，五项学习工具认证不变。不开 browser/terminal，只走 API。
- **预检**：`preflight.py` 要求 DeepSeek 主模型、`config.research_delegate`（Opus 委派且子工具仅 web + scholar-raw）、`openrouter_web` 插件、`RESEARCH_TOOLSETS` 与 scholar-raw 启动路径（`/opt/assisthub-lean/current/adapters/scholar_raw/mcp_server.py`）。现场版本暂用 `/opt/assisthub-school/scholar_raw_mcp.py`，下次发布 release 时把 config 改到上述路径。
- **回滚**：恢复 `/root/runcaihub-backups/school-opus-20261002T205725` 里的 config/.env/auth.json、把 `plugins/school_ingress` 换回 release 软链（原目标记在同目录 `school_ingress.symlink-target`）、删 `plugins/openrouter_web`，重启 `assisthub-school`；sing-box 用 `config.json.pre-anthropic-kr-20261002T205725`。
- **结果导出（research_export，2026-10-02 补）**：`adapters/research_export/mcp_server.py`，标准库 stdio MCP，一个工具 `research_export(refs?, format=competitive_atlas, title?)`。只读本 profile `cache/delegation/subagent-summary-*.txt`（裸文件名、普通文件、拒绝软链；不传 refs 取最近 12 小时），只写 `cache/documents/research_export/<时间>_<标题>/`（Hermes 允许 `MEDIA:` 发送的目录），产出 atlas.md / atlas.json / features.jsonl / features.csv / sources.csv / unresolved.csv，非 JSON 的文字报告原样放进 `reports/`，并打 zip，返回 `MEDIA:<zip>` 由网关发给用户。不开 shell、不读其他路径或其他 profile、不碰仓库和 Core。`RESEARCH_EXPORT_HOME` 在 MCP env 里写死为 profile 路径，预检核对。现场暂放 `/opt/assisthub-school/research_export_mcp.py`，下次 release 切到 `/opt/assisthub-lean/current/adapters/research_export/mcp_server.py`。
- **工具常驻可见**：school 设 `tools.tool_search.enabled: off`。Hermes 默认把 MCP 工具折叠到 tool_search 后面，DeepSeek 看不到 `research_export`，会改派 Opus 重新调研来「导出」。school 总共约 20 个工具，全部展开约 1800 token、每轮不变、可缓存。能力说明里也写明导出用 research_export、不要为导出重新派研究。
