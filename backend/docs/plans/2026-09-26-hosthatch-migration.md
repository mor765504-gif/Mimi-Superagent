# HostHatch 等价迁移：盘点与执行记录

日期：2026-09-26—27。当前状态：生产写入已切至新机；旧机业务持久冻结，保留 SSH/Caddy/代理兼容链。新机服务、采集、SRE、旧 HTTPS 转发及 Hermes GUI 已有实测；用户真实 Clash 原订阅刷新、运行节点与实际流量验收已通过（主协调实测）。本文不含地址、凭据、订阅链接或个人业务内容。

## 当前进度与历史记录说明

前半部保留首次盘点时的历史事实（含当时认证阻塞）；后续阶段记录取代过时状态。当前 root/hermes SSH 均已通过；用户已授权并完成最终冻结、同步和新机业务激活。下述早期准备条目仅为历史，当前状态以本节和末尾验收记录为准。

## 初始准备阶段的权限和执行边界（历史）

主协调负责提供商控制台、认证协助与 Git；远程执行者为唯一远程操作者及本文唯一写入者。已授权旧机私有在线一致性备份，以及空白新机认证成功后的依赖准备、静态文件复制和业务不激活部署。现阶段不停止旧服务、不终止进程、不改 PostgreSQL schema、不删除旧数据，不改 DNS、网络或订阅，不发送消息。添加公钥由主协调等待用户确认后处理；远程执行者未改认证。

先做原功能等价迁移，不扩展到 anti-block 计划的非必要功能，不重写 Moodle。新旧避免双写和重复外发。在上述已授权范围内推进，不增加泛化审批；实际切换和业务激活范围由主协调明确。私有材料仅放 Git 外受限目录，目录0700、文件0600。本轮已在旧机创建私有一致性备份和依赖清单，未复制到 Git 或普通报告。

## 机器身份与认证

- 旧机 SSH 已验证 root 可用。22:33 北京时间实测 2 核、3915 MiB 内存、30 GiB 系统盘，已用约18 GiB、可用约11 GiB。不能作为新机数据。
- 新机由主协调在提供商控制台确认：Running、Hong Kong、2 CPU、8 GiB、35 GB NVMe、Ubuntu 24.04；这些是 UI 证据，尚无 SSH 容量实测。
- 主协调随后在新机 VNC 密码登录成功，未重置密码：free 显示总内存7942 MiB、可用7533 MiB、Swap 0；根文件系统约31 GiB，已用1.5 GiB、可用30 GiB、使用率5%。提供商35 GB产品容量和OS文件系统31 GiB的口径不同，不能据此判定磁盘故障；精确块设备分区仍待核对。
- 主协调从控制台确认网卡已有所分配 IPv6 地址；IPv6实际连通、路由及防火墙未验收。本文不记录前缀或地址。
- 主协调通过控制台核对主机 ED25519 指纹与本地 known_hosts 一致，具体指纹仅留私有执行上下文。用户公钥添加授权仍待确认；远程执行者不再重试新机 SSH。
- 主协调随后从新机控制台只读确认：root SSH目录权限0700，authorized_keys权限0600但长度为0。现有公钥尚未配置，解释了公钥认证拒绝；添加公钥仍待用户确认。未更改认证。
- 22:54、22:56 的严格主机密钥检查因未登记新机密钥退出，未进入用户认证。
- 主协调随后登记初始主机密钥。执行者用旧机成功连接的实际现有密钥显式重试新机，BatchMode、10秒连接超时、严格主机密钥检查；返回 Permission denied (publickey,password)。旧机同一密钥 root 验证成功。执行者未通过 SSH 在新机执行命令，未修改认证；主协调另行通过 VNC 完成上述只读检查。

## 旧机现有生产组件

22:51–22:53 北京时间只读盘点：

- AssistHub：Core、旧 API、Drain、Share Intake、两个 shadow worker。旧 API/PostgreSQL 仍有消费者，不能因存在 Core 就认定冗余。
- Hermes：正式 systemd gateway、两个 desktop-ssh serve，以及 maint、ai-daily、link-intake profile 数据。桌面服务不得按孤儿删除。
- 容器：Moodle、WARP 在运行；WhatsApp 已停止，其持久数据仍保留。
- 基础组件：PostgreSQL、Caddy、sing-box、Docker/containerd、tg-wecom、SRE、SSH、防护和系统服务。
- 业务 timers：gcal-projection、ops-bridge、ops-probe、shadow-discovery、attendance-extract、usage-hermes、usage-pg、api-healthcheck、lark-status、google-sources、secretary-tick、pg-backup、lark-brief、strategy-discovery、ai-daily。
- 基础设施 timers：sre-state、runcaihub-healthcheck、runcaihub-netlog、runcaihub-cert-sync；另有系统维护 timers。
- 脱敏监听结论：业务 Python、Hermes、容器转发存在回环监听；SSH、Caddy、sing-box、PostgreSQL 存在非回环监听。监听不能证明公网可达，防火墙路径尚未核对。不在公开报告记录具体入口拓扑。

## 进程诊断纠正

22:44–22:45 复核：此前被简称为另一 gateway 的进程实际为 `hermes gateway setup`，由 su 启动；身份在两秒样本内稳定，终端已删除、无 socket，约99%单核 CPU，读取调用大量增长但读入字节为0，VmSwap 约65.5 MiB。这是失效 setup 忙循环的强证据，不是正式 gateway。迁移不重建该 setup；旧机未 kill。

两条 serve 具有 desktop-ssh 参数与连接 socket；不能列入确定可瘦身项目。本轮未完整验证两条 sshd 链。正式 gateway 独立存在。

## 数据目录与磁盘预算

以下是旧机目录占用的近似值，不是备份制品大小或完整迁移总量：

| 范围 | MiB |
|---|---:|
| Hermes 主目录（含源码、运行时、profile） | 2868 |
| AssistHub 采集数据（主要是 Moodle profile） | 1217 |
| Lean Core 状态 | 11 |
| PostgreSQL 数据目录 | 73 |
| 部署代码目录 | 176 |
| 已查备份目录 | 35 |
| SRE/WARP/其他已查业务状态及 spool | 约50 |
| 订阅、已查证书/代理配置目录 | 数 MiB |

已查候选目录合计约4.33 GiB；遗漏路径、权限、符号链接目标和最终清单尚需核实，不得当作完整迁移量。

- Moodle profile 内 Cache 894 MiB、Code Cache 184 MiB，合计约1.05 GiB，可考虑从迁移包排除；保留登录、IndexedDB、Local Storage、Sessions 等状态，不整删 profile。排除后已查范围约3.28 GiB。
- Hermes 仓库元数据773 MiB、node_modules 403 MiB、运行时110 MiB：必须先验证源码基线、私有改动和可重建性，当前不算确定可排除量。
- Docker 存储目录3685 MiB，优先恢复挂载数据及重建镜像，不直接复制在线 Docker 存储。此前 docker system df 的镜像与构建缓存存在共享层，不能相加估算可回收空间。
- 日志目录约518 MiB，journal约93.4 MiB；旧日志迁移需求待定。不是当前主要瘦身收益。

## 数据一致性与写入方

- Moodle 数据库目标解析到旧机接口，已证实是本机 PostgreSQL。非模板两库合计约24.3 MiB；在线连接快照不能代表全部周期性写入方。
- 已知 Moodle 采集器写 PostgreSQL 并追加 spool。旧 API、shadow worker、attendance 提取和其他 timer 的完整写入清单待切换前核对，不宣称已穷尽。
- Core 进程打开自身 SQLite；Hermes 打开主库与多个 profile 状态库。仓库契约为 Core 单写者。
- 后续建议 PostgreSQL 一致性逻辑备份并保留角色/权限；SQLite 使用一致性 backup 方法并包含引用 blobs、去重、回执和队列状态。不得直接复制在线主库文件冒充一致性备份。
- 单库一致性不代表 PG→spool→Core 跨组件一致性。最终切换需要限定写入冻结、队列处理、最终增量和恢复验证；均未执行。
- 已读现有 PG backup 脚本：使用逻辑 custom dump，但会按保留数删除旧备份。本轮没有执行该脚本，而是独立导出，避免触发删除。

## 登录、消息与网络依赖

- 保留 Hermes persona、skills、profile、会话/去重及授权状态，私密传输；桌面入口需重新指向新机。
- 飞书/其他消息入口及 Google 写回、简报等外发任务不得在两机并行启用。新机恢复验证阶段保持业务执行与外发禁用，具体实现须先明确授权。
- 保留旧 API/数据库/队列兼容依赖、Moodle 登录状态、WARP 状态、Caddy 证书状态、代理身份和正式订阅。
- DNS、证书签发/续期、证书同步、订阅发布、设备刷新各为独立验收项；本轮未改动或验证新机端到端入口。
- anti-block 计划中的历史实施记录不得代替当前配置基线；迁移只做必要等价改动，额外功能另行决定。

## 初始准备阶段的计划与回退边界（历史）

1. 主协调完成新机认证协助；只读验证 OS、CPU/RAM、挂载、空间、现有数据、IPv6。
2. 确认私密材料目录、最终迁移清单、依赖版本及恢复顺序，准备一致性备份并做完整性检查。
3. 按明确范围部署新机，保持调度、消息与写回不激活；验证数据库/队列与读取接口。
4. 批准切换窗口后控制单写者，完成最终同步；分开验收消息入口、网络入口和物理客户端。
5. 新机未接受写入前可保持旧机继续服务；新机开始写入后，回退须先处理数据分叉，不能直接开启旧写入方。

尚未执行：跨机传输、新机安装/恢复、生产服务停止/启动、DNS/订阅切换、外发消息、新机功能验收。已执行的隔离恢复仅发生在旧机私有备份目录，不是生产恢复。无任何迁移完成声明。


## 在线备份完成 checkpoint（约23:01北京时间）

开始前旧机可用空间约10.3 GiB，设置至少2 GiB余量检查后开始。未暂停写入服务，未改任何生产数据库 schema。

- 本机两库各自执行 pg_dump custom 导出，均成功；两份 archive 经 pg_restore --list 可读，大小约3.13 MiB和2 KiB。这是制品可读验证，尚不是 PostgreSQL 完整恢复演练。
- pg_dumpall --globals-only 成功，角色权限材料包含敏感信息，仅保存在私有备份目录。
- 使用既有 Core sqlite3 backup 实现做快照，引用 blob 数为0；随后恢复至独立备份检查目录，完整性及行数对照通过。
- Hermes 主目录4个 SQLite 库及三个 profile 各自的状态库，共7份在线 backup，全部 PRAGMA integrity_check 通过。没有raw复制活动SQLite文件。
- 已对备份制品生成一次完整性摘要，写入私有manifest；未反复哈希未变更制品。私有依赖清单另存，不将其误当作源代码或公开证据。
- 备份及依赖材料共29个文件，总计约33.3 MiB；文件均0600、目录均0700，权限检查无异常。备份后仍约10.3 GiB可用。
- 私有源路径、数据库身份和域名仅记录于Git外清单；普通报告不列认证值、地址或域名拓扑。
- 这些是各数据库在线准备快照，不保证跨库/队列同一时点，也不包含后续写入。最终切换仍需再做一致性收口。

## 切换依赖补核

### systemd user与定时入口

检查了系统user-unit目录、root与Hermes用户配置目录，以及两个运行中的user manager。未发现自定义Hermes/AssistHub user service；列出的user services为系统组件且inactive，另有一个not-found的系统单元引用。不能把system-level gateway或desktop-ssh serve当成user unit迁移。

root与Hermes的crontab查询返回无表；系统cron目录内容尚未完整核对，不能据此宣称无其他cron入口。业务systemd timers仍需按前述清单迁移并保持新机不激活。

### Hermes启动路径

实际环境是仓库下的 `venv`，不是 `.venv`。用户启动器使用bash shebang并exec绝对路径的venv Python与Hermes入口；venv Python解析到 `.hermes-runtime` 中的特定CPython安装，三个运行实例的解释器路径与其一致。

已清点venv bin中56个绝对shebang脚本；路径细节留私有依赖材料。不能假设venv可任意换目录。优先保持原用户home/代码路径布局，或者逐项验证重建后的启动器、解释器与依赖；本轮没有升级、安装或修改。

### Caddy与证书

离线适配现有Caddy配置，发现两个vhost domain，均为嵌入旧机地址的sslip域名，及两个反代upstream。具体值在0600私有清单。旧域名不能直接当作新机正式入口；域名选定、证书覆盖/签发、回调和订阅链接映射是实际切换依赖，不代表获准立即改DNS或发布。

### Neon与本机PostgreSQL

所查配置及运行环境共发现5处Neon连接引用，全部来自带日期的retired/neon备份配置；所查运行环境未发现Neon引用，systemd配置也未引用这5个备份文件。本机数据库端点与旧机接口匹配。

当前证据不支持将Neon认定为仍在使用的生产库，也不证明远端账户已删除。未连接外部Neon、未导出或更改远端库。历史配置私密保留，不在迁移时误启用。

### spool生产者

已确认Moodle collector经lean_mapping追加spool，attendance extractor的pipeline包含spool写入路径。磁盘source目录为moodle、attendance，采样时两者均无文件；空队列只是瞬时状态。

多个运行Python进程带spool/Core socket配置，其中包含drain/适配器，不能仅凭环境键认定都是生产者。代码引用中的库、drain、历史备份和测试也不能算生产者。切换前仍需逐一核对有效unit的入口和periodic job，排除在最终快照后再次入队。Google/usage等可能直接走Core接口，也要纳入单写者/不重复外发边界。

### 体积口径

已测约4.33 GiB候选树、排除两项浏览器缓存后约3.28 GiB，仍是保守准备预算，不是最终必迁字节数。新增数据库备份约33.3 MiB是独立在线快照制品，不与原数据库占用混称为净业务数据；源码、运行时、历史仓库和活动浏览器状态仍需按迁移清单区分。空间目前足够，不为缩减体积删除或重写生产内容。


## 本checkpoint结束状态

执行者已完成授权的旧机在线数据库备份、隔离Core恢复检查、备份权限检查和有界依赖盘点，并更新本文；所有本轮命令均已结束，无后台迁移任务。未扩大为静态全量打包或新机安装。

唯一当前推进阻塞：新机添加现有公钥尚待用户确认。主协调可提交准备checkpoint；远程执行者不操作Git。取得确认并完成公钥配置后，再执行已授权的新机只读核验、依赖准备和静态复制，保持业务不激活。后续新机部署尚未发生。


## 执行进度更新：新机基础准备已完成

新机现已通过现有公钥SSH验证root；实测内存7942 MiB、根盘31 GiB/约30 GiB可用。已建立安装期禁止服务自动启动策略及基础服务activation条件；安装Ubuntu基础依赖、PostgreSQL16、Caddy，Docker CE/CLI保持旧机29.7.2版本。业务尚未传输或激活。

2 GiB swap已创建、0600、启用且写入fstab，通过挂载配置验证。未触动旧机swap或服务。依赖安装完成，无应用主版本升级。后台无业务容器启动。

账户准备遇到新机系统UID/GID占用差异，正在按用户名映射处理，不覆盖现有系统账户；Hermes桌面账户和运行时尚未就绪。数据库额外在线快照与静态传输准备中，主协调可据此报告阶段状态。


### 阶段：依赖与桌面SSH账户

新机Docker CE/CLI 29.7.2安装完成；业务仍未激活。Hermes用户UID/GID 1001及原authorized_keys已迁移，仅迁移公钥，现有密钥通过新机22端口登录Hermes账户实测exit0。桌面运行时仍在传输准备，待其就绪后再启动预连接。TG桥用户旧UID与新系统时间服务冲突，采用新UID997、保留业务组并计划按名称修正文件归属，未覆盖系统账户。

附加浏览器SQLite在线快照检查超过单次90秒会话预算，核心业务DB备份此前已完成；正在确认附加快照结果，未重复创建或对旧业务进程做终止操作。


### 阶段：正在传输与追加验证授权

静态数据已通过双SSH流式管道开始传输，跳过Git历史、SSH私钥、浏览器缓存/活动LevelDB和活动SQLite原文件；备份制品单独传输。首38秒约58 MiB压缩流，约1.54 MiB/s。最终压缩体积未知，按已查非缓存源体积保守上界约30分钟，通常将随实测收敛；传输未完成。

附加SQLite检查完成25项，其中14份在线快照通过，11个浏览器非核心库超时；不将部分备份冒充完整浏览器profile。后续需说明浏览器登录/Local Storage恢复覆盖范围。原Core和Hermes业务库快照均已通过，未受影响。

用户追加授权：配置/防火墙通过后，可激活新机Caddy、sing-box、WARP，以及本机PostgreSQL和无外部写入jobs的隔离Core做真实验证；Moodle、gateway、shadow、drain、外发/Google写回/简报/timers仍停用。新旧入口并存验证，不自动迁移DNS或发送通知。


### 阶段：新机PostgreSQL恢复通过

私有备份已传入新机，27个制品与旧机manifest哈希一致。新机PostgreSQL16以仅IPv4/IPv6回环监听启动，角色/权限及两库恢复全部exit0；业务库40张用户表、未验证约束数0，另一库无用户表。旧机继续运行，尚未切换任何写入方。

静态预复制已传约256 MiB压缩流（160秒，约1.60 MiB/s），仍在进行。Moodle/WARP原镜像也正在传输，未启动业务容器。浏览器非缓存profile另行完整预复制到受限暂存目录，保留Cookies/LocalStorage/IndexedDB/Sessions，明确未验收一致性；最终窗口停旧collector后补齐，当前不再追求额外全量在线浏览器备份。


### 阶段：浏览器预复制完成、静态与镜像继续

完整非缓存浏览器profile预复制已成功（双端exit0，79秒），仅暂存、未启动Chrome、未认定一致性。静态流至242秒已传约354 MiB压缩数据，平均1.46 MiB/s；镜像流77秒约71 MiB，平均0.92 MiB/s。两条流共享带宽，继续执行；剩余压缩量未知，保守总窗口仍按30分钟上界，不承诺未经测量的完成时点。

旧机当前网络配置已确认仅保留现有HY2与REALITY入站；新机将迁移同协议与身份，不恢复历史已关闭入口，不顺带实施额外anti-block功能。


### 阶段：Core数据恢复通过

新机Core数据库已从一致性快照恢复，完整性和manifest行数对照通过；尚未启动Core。静态tar尚在解包，current链接暂不可用，验证改用已完整到达的固定release目录，待流结束再检查最终链接；没有修改旧机代码。静态流366秒约487 MiB压缩数据，正在继续；网络候选配置单独在私有目录准备，尚未公开新入口。


### 阶段：新机网络入口开始验证

新机已应用独立入站防护，保留管理SSH、Web/TLS及现有两种代理必要入口；PostgreSQL仍仅回环。新Caddy配置按新机对应域名生成且validate通过，Caddy已active，未启动业务写入方。私有原身份保留，REALITY握手策略不扩展为anti-block改造。正在验证新域名证书和生成新机候选订阅；旧机入口未变。

静态流593秒约557 MiB压缩数据、均速0.94 MiB/s；镜像流446秒约273 MiB、0.61 MiB/s。两流共享带宽，仍在推进；总量未完结前不把已传体积当作完整交付。


### 网络阶段：新TLS已实测，订阅适配处理中

新域名解析与新机一致，Caddy取得新证书；从新机建立真实TLS连接并完成系统信任验证（TLS1.3），sing-box配置check通过。订阅生成遇到旧安装模块的context校验拒绝，正在核对必要的地址常量同步，尚不宣布新订阅可用；不绕过校验、不改变旧机发布。


### 域名证据纠正

Caddy两项host中，仅新IPv4对应sslip域名已按新机改写并完成DNS/TLS验证。另一项是原配置遗留的旧IPv6地址域名HTTP兜底块，并非已验证的新IPv6入口，也不表示DNS迁移成功；不能把此前“两个域名均已改为新机”的概括用于验收。旧域名/客户端未调整。主协调Mac探针仅验证新IPv4入口；遗留HTTP host暂作为兼容配置保留，是否替换须结合新IPv6实测决定。


### 阶段：静态传输完成与Mac TLS证据

静态双SSH传输完成，双端exit0，压缩流775015770字节（约739 MiB），耗时762秒。正在安装暂存树并逐项保持业务unit/timer禁用，恢复Hermes数据库与浏览器预复制。镜像传输仍在继续。新机订阅生成器和独立校验器的旧地址常量已同步为新入口后校验通过；sing-box首次启动因尚未安装私有EnvironmentFile失败，随静态依赖落位后重试，不绕过缺失配置。

主协调Mac证据：默认路由受现有代理TUN影响，不能称直连；随后绑定物理接口、禁用环境代理并固定新域名解析到新机后，HTTPS返回HTTP404、证书校验成功，远端地址与新机一致。这证明该条件下HTTPS入口可达，不是代理协议或应用业务验收。Mac Mihomo节点探针由主协调独立执行。


### 阶段：静态安装与新代理入站就绪

静态安装、Hermes快照放置、浏览器预复制安装均成功；48个业务service/timer有启动条件隔离且无意外active项。新sing-box所需私有EnvironmentFile到位后check和启动均成功，Caddy/sing-box现active。候选订阅生成及独立上下文校验通过，新机私有客户端引用位于 `/var/backups/assisthub-migration/client-test-reference.private.json`（仅受限SSH读取，包含订阅文件定位，不在普通报告展开）；主协调可开始独立节点验收。WARP镜像传输仍在进行，暂不能把WARP出口计为通过。

Hermes运行时路径已到位，但用户权限执行检查尚失败，正在修复新机路径权限/依赖，不宣称桌面serve就绪；TG桥Python基本导入通过。旧机未停。


### New endpoint diagnostic checkpoint

Coordinator: HTTPS bound to physical interface with fixed resolution passed certificate verification; root HTTP404 is not application acceptance. Independent client: AI HY2 passed; other three nodes failed; IPv6 nodes not supplied/tested.

Read-only server evidence: REALITY handshake target DNS lookup receives connection refused, as does HK direct target lookup. systemd-resolved is failed; resolv.conf uses loopback resolver; no UDP53 listener; public-domain getent failed. Direct outbound has no IPv4/IPv6 source address or interface binding. DNS failure is confirmed; old IPv6 binding or key mismatch is not established. No DNS restart/change in this diagnostic step.

Image transfer completed: 1,261,060,189 compressed bytes, both endpoints exit0. Static-copy root-directory permission defect corrected to root:root 0755 and Hermes home ownership corrected; Hermes runtime import passes, version0.21.4. Business activation and cutover remain pending.


### Resolver repair verified 2026-09-26T15:45:20.496245+00:00

Root cause: systemd-resolved had exited with 200/CHDIR and journal socket permission denied during the previously recorded static-copy root permission defect. Root permissions were already corrected to 0755, but resolved remained failed after its restart limit. No custom drop-ins, RootDirectory or RootImage were present; vendor ProtectSystem=strict and ProtectHome=yes remain unchanged. resolv.conf remains the provider system stub symlink. Resetting failed state and starting systemd-resolved restored active status and two UDP53 listeners. Both REALITY handshake target and HK direct test target now resolve and complete certificate-verified TLS1.3 from the new server. sing-box remains active without restart or key/fingerprint/config changes; provider network unchanged. Coordinator can now repeat the four-node physical-interface client test; end-to-end node acceptance remains pending that result.


### Application preflight checkpoint

Coordinator physical-interface independent Mihomo tests after DNS repair: all four IPv4 nodes passed 3/3 HTTPS requests, curl0 and TLS1.3. HK REALITY 1.45/0.40/0.13s, HK HY2 0.11/0.11/0.08s (HK exit); AI REALITY 0.96/0.73/0.75s, AI HY2 0.61/0.65/0.61s (KR exit). These are coordinator observations; IPv6 remains unprovided/unaccepted.

New systemd-networkd/socket and timesyncd were also left failed after the directory permission incident. Clearing failed state and starting the existing vendor units restored them without changing network configuration; failed unit count is now zero. Core started with IPAddressDeny=any plus localhost allowance. Unix-socket read-only ping passes: schema7, contract1.0, SQLite3.45.1. Business-wide activation flag remains absent.

Hermes temporary serve on a fresh private HOME, in a private network namespace and read-only filesystem except its temporary home, returned HTTP200 at /api/health. Only GET health was called; the temporary unit was stopped afterward. This proves backend startup/health, not migrated-session GUI acceptance. Source startup can create background hosted-room/desktop scheduler activity, so using the production snapshot for an unrestricted probe was avoided. Old and new noninteractive hermes --version both exit0 and both show the missing GITHUB_PERSONAL_ACCESS_TOKEN reference warning: pre-existing parity, no credential fabricated or reset.


### API, WARP, collector and publisher preparation

API isolated startup passed /health: status/database/query_database all ok, restart count0. It binds loopback and systemd restricts IP traffic to localhost. WARP image is running with original 300MiB cap, loopback SOCKS publication and existing private state; warp-cli reports Connected. Temporary Hermes serve is stopped.

Moodle image contains pg and Playwright Node packages. A one-shot probe replaced the collector entrypoint, opened a READ ONLY transaction against restored local PG and succeeded; no collector/browser/login started. An inactive collector container is prepared with restart=no, original data/spool mounts and loopback-only published ports. PG now listens only on loopbacks and the dedicated collector Docker bridge gateway; SCRAM authentication and an interface/subnet-specific firewall allowance are used, not a public PG listener.

SRE state publisher explicitly uses its dedicated deploy key. Its public key is not present in old root or hermes authorized_keys; configured repository matches the intended GitHub project. Dedicated key and repository metadata were privately copied with key0600; GitHub-side key scopes were not independently enumerated. New publishing timer remains disabled and gated; old publisher remains sole active writer. Final freeze must refresh publisher repository/state as well.

IPv6 scope evidence: old currently published subscription tree has 10 files, zero references to per-user IPv6 addresses; both YAML files omit IPv6 nodes. The four-node v2 output therefore preserves current publication behavior. Legacy generator still supports IPv6, but no active legacy publication was observed. New provider IPv6 HTTPS egress passed curl0 HTTP200; no additional per-user addresses or IPv6 nodes have been introduced, and physical-client IPv6 acceptance remains untested.


### 即时进度 2026-09-26T15:58:58.058884+00:00

API /health 三项均ok；Core ping通过。Moodle专用Docker桥接网络下的一次性PG READ ONLY探针退出0；collector容器created、restart=no，未启动Chrome或采集。WARP实际SOCKS代理HTTPS返回200、curl0。SRE专用deploy key、Git元数据和既有GitHub主机信任已私密迁入，发布timer保持停用。新机业务active清单仅Core/API，systemd失败项0。当前内存available7231MiB、swap使用0/2047MiB，根盘已用15GiB、余17GiB。

当前正在收束切换清单、旧回调过渡和部署差异归档；无仍在运行的镜像传输。没有当前技术失败阻塞基础预备状态；最终数据一致性、真实桌面GUI/登录态/消息业务验收尚未完成，必须等协调切换窗口。IPv6不阻塞应用准备。


### 冻结阶段报告（写入时间：北京时间2026-09-27 00:03:27；非冻结事件时间）

协调确认本机Hermes已退出后，旧机已停止16个业务timers、9个活动业务services及Moodle容器；停止命令全部退出0，清单内活动writer剩余0。桌面serve未发现需额外终止的进程。旧SSH/Caddy/sing-box继续active。正在执行最终PG逻辑导出、8份SQLite一致性备份和最终可变状态同步；新机尚未接受业务写入。


### 最终同步阶段报告（写入时间：北京时间2026-09-27 00:07:42）

传输已结束，无仍运行的数据传输：最终可变状态压缩224,415,988字节、108秒、双端退出0；另补充tg-wecom/data退出0。新机15个状态目录已落位、8份SQLite完整性通过、两库PG最终恢复退出0、6个既有Persistent timer stamps已保留，时区对齐旧机Asia/Kuala_Lumpur。无当前失败；正在执行最小启动前校验并立即启用旧机原活动集合，不重复静态源码或镜像迁移。


### 激活阶段报告（写入时间：北京时间2026-09-27 00:08:52；非激活开始时间）

已恢复原25个enabled单元；原9个活动业务服务启动命令退出0，Core/API/Drain/Share Intake/Hermes gateway/SRE agent/tg-wecom/两个shadow worker全部active。新机从此已进入可产生业务写入阶段，不能直接恢复旧writer；回退必须先冻结新写入并对账。最终状态和数据库已同步，允许主协调进行新机桌面GUI验收。旧机原writer仍保持停止。Moodle及原活动timers正在完成启用，旧Caddy兼容反代正在加载已校验候选。


### 切换后验收与旧机持久冻结

- 精确时间（北京时间）：首个旧业务停止事件 2026-09-27 00:01:51.395830；冻结确认 00:01:57.465150；新机业务激活开始 00:08:16.295289。首停至开始激活约6分25秒，不等同所有用户可用性的精确中断时长。
- 原9个业务services、16个活动timers、新Moodle已启用。旧42个业务单元及worker模板均加载migration hold；放行文件不存在，条件验证为false。原25个enabled单元已disable，旧Moodle exited且restart=no。未通过重启旧机或启动旧writer演示验证。旧SSH/Caddy/sing-box仍active且enabled。
- 原启用/重启状态保存在旧机私有备份目录的 `cutover-baseline.private.json`、`persistent-hold-before.private.json`；回退先冻结新机、核对并回灌新增数据，之后才允许撤销旧hold和恢复原状态，禁止直接重启旧writer。
- 旧Caddy已加载并持久化兼容反代，原Caddyfile保留。只读实测旧HTTPS订阅HTTP200、证书验证0，内容与新订阅哈希一致；旧API健康路由HTTP200、status=ok。不是DNS迁移；旧sslip域名仍依赖旧机转发。
- Moodle 00:11:33完成新机首轮采集，health=ready、courses=9、assignments=24，PG新增sync_run=success、items_seen=33；attendance watcher=ok。证明已有登录态足以完成该轮读取，未执行签到/作业提交或发测试消息。spool attendance/moodle当前文件计数均0，Drain active；空队列本身不是所有下游业务语义验收。
- gateway active、重启0，日志出现connected且无该段ERROR/failed。协调真实Hermes GUI显示HostHatch HK、Gateway ready、backend0.21.4，历史会话与三个既有profile可见，未发新消息。
- SRE新机定时发布退出成功，切换后产生新的本地引用；本地HEAD与代码在成功push后才更新的origin/state/vps引用一致。旧发布者停用并有hold；未手工执行Git操作或额外触发发布。
- 实际部署源码差异归档在 `hosthatch-migration-assets/installed-source-drift.redacted.patch` 与 `installed-source-baselines.json`：subs.py、infra_validation.py、runcaihub-cert-sync。仅主机地址/域名适配，OLD_HOST/NEW_HOST占位区分；旧、新已安装文件SHA256记录基线，未伪称对应某个仓库commit。脱敏patch仅供审查，不能直接应用。
- 仍未验收：客户端IPv6、消息收发业务回执、外部写回全链路，以及认证后的模型会话。没有发送测试消息或发起模型会话。当前旧发布订阅本就没有IPv6节点；新机IPv6服务器HTTPS外连通过。百度请求未采单请求规则轨迹，不宣称已观测DIRECT。不得将这些未验收项记为通过。


### 收尾观测（北京时间2026-09-27 00:18—00:19）

新机内存总7942MiB、available6039MiB；swap使用214/2047MiB。短样本vmstat的两个实时区间si/so均0，memory PSI avg10/avg60均0，不能把已有swap占用称为当前内存压力。Moodle cgroup约417.3MiB/1GiB，WARP138.4MiB/300MiB；根文件系统约31GiB、已用15GiB、余16GiB。systemd failed项0。6个Persistent timers均有保留的stamp，没有为了抑制补跑伪造时间戳；任务回执随最终数据库/状态迁入。

旧机持久冻结复核：42/42单元migration hold已加载，放行条件不存在；业务active0、enabled0；旧Moodle与原已停止WhatsApp均exited/restart=no。旧WARP继续running/unless-stopped，属于明确保留的网络兼容组件。旧Caddy兼容配置已写入受限配置文件并通过systemd启动/重载drop-in持久引用，原Caddyfile保留；未实际重启验证。新机证书同步脚本已适配新证书域名，网络证书同步timer已启用；临时apt禁止自启文件已撤除，未进行应用runtime主版本升级。

交付范围：本记录及hosthatch-migration-assets两份脱敏审查制品由协调负责Git审查/提交；执行者未做Git操作。私有最终快照、原启用集合和回退材料仍在两机受限备份目录，未删除旧数据。真实Clash验收已由协调完成，见下节；独立探针结果未替代真实客户端验收。


### 最终真实客户端验收与时间口径

以下来自主协调实际运行客户端的验收，不是执行者重复测试。Hermes GUI已通过，未发送新消息。Clash原生UI仅将现选订阅URL的host改为新机，保存后明确点击刷新；原entry UID和覆写保留。缓存与运行配置的四节点均为新host，运行末规则为 `MATCH,HK`。实际controller Unix socket显示：`HK=HK-REALITY-V4`、`AI=AI-AUTO`、`AI-AUTO=AI-REALITY-V4`。

经真实运行实例的mixed监听请求：Cloudflare trace为curl0/HTTP200、locHK、0.25秒；OpenAI models端点为curl0/HTTP401、1.34秒（未认证的预期响应，仅证实网络可达，不是模型会话验收）；百度为curl0/HTTP200、1.63秒。没有采百度单请求规则轨迹，因此不宣称已观测DIRECT。独立探针Mihomo已停止。原始 `actual-clash-results.json` 为本机私有证据，不进入Git。

时间统一采用北京时间（UTC+8）：00:01:51.395830是旧机journal首个停止事件；00:01:57.465150是冻结记录确认；00:08:16.295289是新机业务激活记录的开始时间。00:03:27与00:08:52仅分别是冻结阶段报告、激活阶段报告的写入时间，不能替代实际事件时间。00:07:42为最终同步阶段报告写入时间，未冒充更细粒度的传输完成时间。

本轮执行已收束，执行者停止编辑本报告及脱敏制品；后续由主协调审查、提交和推送。未完成项保持上文限定范围，不再扩展测试。旧机仍为持久停写兼容节点，不能未经新机冻结与数据对账直接恢复旧writer。
