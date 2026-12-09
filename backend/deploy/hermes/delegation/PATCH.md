# DGP：Hermes 子代理配置白名单补丁

## 2026-09-30 真实 DGP lazy scope blocker 修复（v2，待总控安装）

本节覆盖下文 v1 历史记录中的工具表判断和部署步骤；其他配置及保护保持原样。
本轮只读取得 `/opt/hermes-agent` 的 Python 源码，保存在本机
`.private/dgp/vps-hermes/`，没有读取会话、邮件正文或输出凭据，没有生产修改、模型调用、Git 操作。

**根因：** 原生 `agent/agent_init.py::_load_tools` 把模型可见 schema 存入
`valid_tool_names`。`tools/tool_search.py::assemble_tool_defs` 在 lazy 模式下把 MCP
schema 换成 `tool_search`、`tool_describe`、`tool_call` 三个桥接 schema。
v1 将此展示表误当完整执行权限表，因此合法的两个只读 toolset 与父表交集为空，
复现了 Lark 第二次调用的完整 `empty intersection with parent's available tool table` 错误。
另一个同源失败是：即使父预检通过，lazy 子表也因包含三个桥接名而被 v1 拒绝。
第一次 `tasks` JSON 格式错误独立于本问题；继续用原生支持的任务数组，不放宽任务校验。

**最小改动：** 仅改变 `tools/delegate_tool_toolsets.py` 的权限表解释。
新增 marker `assisthub-delegation-lazy-scope-v2`；原三个 v1 marker 保留。
直接表仍以 `valid_tool_names` 为准；有完整原生桥接表时，调用原生执行器正在使用的
`agent.tool_executor._tool_search_scoped_names(agent)`，得到同一会话实际可调用的 deferred 名称。
该函数通过父/子自身的 `enabled_toolsets`、`disabled_toolsets` 和原生 schema 可用性过滤，
调用 `get_tool_definitions(..., skip_tool_search_assembly=True)`；不调用全局 get_all_tools，
不使用其他会话的工具表，不从任意注册工具反推父权限。
lazy 路径要求显式、非空 enabled 范围；`None`（原生全工具语义）、空范围、空 deferred
结果、缺失桥接项或 schema/name 不一致均拒绝。查询前后恢复原生进程级 last-resolved 表。

子代理 `enabled_toolsets` 仍仅限两个 `-ro` 集；直接业务工具及桥接后能到达的业务工具，
都必须同时属于解析后的只读白名单与父有效权限表。三个桥接工具是原生调用机制，
不获得额外业务权限；其背后出现 Gmail 写工具、Binance、Core、Feishu、递归 delegation
等越界工具仍拒绝。`GWS_READ_ONLY=1` 的 server-side tools/list、tools/call 校验维持原样，
不把名称含 `-ro` 本身当作只读证明。子构造拒绝仍 close 并不进入模型运行。

**验证：** 生产 v1 源码副本上先运行新增回归得到红灯，复现父空交集及子桥接误拒绝；
修复后 Python 3.11 下 **18 项 DGP unittest 全通过**，包含 3 项原生 composite unittest
和 2 个原生 scope 测试方法（在既有适配用例内执行）。新增检查包括：

- 从生产源码 AST 原样执行原生 assembly、classification、bridge schema 和 scoped-names 函数，
  验证 lazy/full 父子四种组合；registry/schema 输入为确定性离线 fixture。
- 正常模型 registry handler → delegate_task → 子构造路径在 lazy/full 均成功到达离线 batch 边界。
- 父空表、空 enabled、lazy enabled=None、disabled 排除两组只读集、查询异常均拒绝；
  full 父表缺失的工具不会被全局注册表补回；越界直接/隐藏工具均拒绝。
- 精确 v1 升级与干净源码首次安装得到相同 v2 字节；重复安装幂等；部分 marker 或缺锚点零修改。

以上没有真实 AIAgent 模型循环或邮箱访问。上游全套 pytest 未运行（环境未安装 pytest）；
parent 自行查询的成功不能计作子验收。

### 最小安装 contract（总控操作，本轮未执行）

已部署 v1 的三个模块须完整匹配脚本内旧 payload；否则脚本非零退出且不写入任何模块。
合法 v1 升级只写 `tools/delegate_tool_toolsets.py`，其余两个文件仅检查；不修改 profile、
MCP cache、provider、密钥或模型，不重装包。`/opt/hermes-agent` 为 root-owned，由总控
以已有部署权限安装，保持 root 所有权；不转给 gateway 用户写权限。

```sh
src=/opt/hermes-agent
repo=/path/to/assisthub-release
PYTHONDONTWRITEBYTECODE=1 "$src/venv/bin/python" \
  "$repo/deploy/hermes/test_patch_hermes_delegation.py" --source-root "$src" -v
# 在既有维护窗口中，先备份三个 delegate_tool{,_config,_toolsets}.py 到本轮私有回滚目录。
PYTHONDONTWRITEBYTECODE=1 "$src/venv/bin/python" \
  "$repo/deploy/hermes/patch_hermes_delegation.py" "$src"
# 同命令再次运行应全部 already patched。
```

安装前确认 **gateway 的实际 ExecStart 指向此 src**。如果主 gateway 仍用
`/home/hermes/.hermes/hermes-agent`，只改 `/opt` 不会修复其委派；由总控在既定切换中
统一 runtime，或对实际加载的同版本源码执行同一补丁。不要仅凭 school 使用 `/opt` 推定主 gateway 已切换。
安装后只清三个受影响模块的既有 `.pyc`（沿用下文精确范围），按既定服务窗口重启一次，
新会话重试那一封普通邮件的 DGP。无需修改或清空 MCP schema cache；它不是本次根因。
失败回滚只恢复备份源码并重启，配置/凭据/数据库/会话均不改。

验收证据须包含真实 child 创建、两个 `-ro` 子 toolsets、有效业务 schema 只读交集、
子模型自身工具调用与 usage；可见表若为三个桥接名，另核对桥接底层工具名。
必须由 child 返回结果，parent fallback 不算通过。本包不宣称线上 DGP 已恢复。

## 2026-09-30 收尾复核

本补丁已在 default 生产 profile 启用，旧 WIP 提交标题及下文原始施工记录中的“未部署”
只描述当时的交付状态。16:21 +08 复核三个源码 marker、配置白名单、两个 server 的
`GWS_READ_ONLY=1` 及五个既有 profile connected。源码来源 `area/deleg-patch@0a7f90d`。
本轮对本地提供副本与生产源码的**临时副本**分别重跑下文 13 项离线用例，均通过；
另复核 Google Workspace MCP 的三项只读模式用例，覆盖 tools/list、读取和写调用拒绝。
这些结果不等于真实子代理模型/邮箱查询或 Lark 端验收；实际子工具表和首次查询仍待核验。

生产配置及三个源码文件的同组回滚位置见
[本轮交接](../../../docs/history/2026-09-29-mimi-upgrade/HANDOVER-2026-09-30.md)。下文保留部署方法与原始测试边界。

基线：AssistHub `e949810f29540418340bc1ab44ad817c98da9287`，输入为提供的生产
Hermes 0.21.4 源码副本 `.private/dgp/vps-hermes/`。本包仅交付四个指定文件，
改动留给总控提交；没有提交、push、合并、SSH、生产修改或模型/邮箱 API 调用。

## 行为与源码位置

以下 `file:line` 相对于**打补丁后的提供副本**；升级或其他补丁会改变行号。

| 位置 | 改动 |
| --- | --- |
| `tools/delegate_tool_config.py:437` | `_load_config(strict=True)` 用于创建子代理。先检查 profile 原始 YAML，再读合并配置；读取/解析失败、delegation 非 mapping、合并时丢掉 child_toolsets 都拒绝。不借旧 CLI 配置回退。显式 `HERMES_IGNORE_USER_CONFIG=1` 仍按原版选用 CLI 配置。其他旧调用保持默认非 strict。 |
| `tools/delegate_tool_toolsets.py:77` | 保存原版解析器，只给 MCP 自动继承加内部开关；无白名单时仍走原逻辑。 |
| `tools/delegate_tool_toolsets.py:128` | `delegation.child_toolsets` 必须是非空字符串列表。不存在该键表示兼容原版；`null`、空列表、字符串等均拒绝，不能解释成“继承全部”。 |
| `tools/delegate_tool_toolsets.py:140` | 使用已有父 composite 展开与交集逻辑。白名单路径强制关闭 MCP 补回，并过滤 orchestrator 自动追加的 delegation；无可用父范围、空交集（含父实际工具表为空）或解析异常抛明确 ValueError。内部调用若另传 toolsets，继续取交集，不能扩大配置权限。 |
| `tools/delegate_tool_toolsets.py:178` | 校验构造后 enabled_toolsets、valid_tool_names 和实际 schema 表：须非空且一致，工具名称同时属于已解析白名单和父实际工具表；原生 Feishu、其他 MCP、Core 等补回一律拒绝。 |
| `tools/delegate_tool.py:201` | 构造子代理用同一配置快照解析权限，避免配置重复读取造成校验与构造不一致。仍显式传 enabled/disabled toolsets、platform=subagent。 |
| `tools/delegate_tool.py:253` | 在子代理运行前校验实际工具表；拒绝时 close 子代理，并沿用原版异常路径释放专用 SessionDB 句柄，不跑模型。 |
| `tools/delegate_tool.py:393` / `:409` | 普通模型调用的 `_build_children` 做批次权限预检，并把可信 child_toolsets 传到构造器；不存在配置键时仍传 None。错误经现有 tool_error 返回，不降级成全继承。 |
| `tools/delegate_tool.py:491` | spawn 入口先严格读取/验证配置，错误返回 JSON 工具错误。list/steer/stop 仍走原控制路径。 |

补丁脚本检查所有文件的唯一锚点及 Python 语法后才写文件。幂等不是只看 marker：
已有 marker 时还要逐项核对替换内容；不完整补丁也非零退出、零修改。
这里的“零修改”针对锚点/语法校验失败；写入期间断电或文件系统故障不保证跨文件事务，部署前须备份。
脚本不自动改 config、不填密钥、不做发现或重启。没有在 defaults 放入 child_toolsets，
避免给未设置该键的 profile 默认开启白名单。

有效配置且未设置 child_toolsets 时，工具解析和模型构造参数与原版一致；
损坏/无法读取配置时 spawn 会拒绝，即使无法判断损坏文件里是否曾有白名单，这是失败关闭的边界。
本补丁也约束直接调用 `_build_child_agent` 的内部消费者（例如 review）；他们不能绕过本 profile 的白名单。

## 配置前提

合并 [config.child-allowlist.yaml](config.child-allowlist.yaml) 的 delegation 块，保留其他既有
委派键和配置。模型 DeepSeek / deepseek-flash、reasoning none、6 次迭代、深度 1、并发槽 1、
摘要正文 1000 字符、禁用 fallback。并发 1 沿用 Hermes 的批次/后台槽语义，
不是跨进程全部同步任务的全局锁；摘要上限也不校验行数或自动脱敏正文。

**`platform_toolsets.feishu` 只在现有列表末尾追加 `delegation`，已有时不重复；其余不动。**
不把原列表替换成两个邮箱，不删 Core/web/todo，不全局禁用原生平台工具。
其他平台、mcp_servers、agent.disabled_toolsets 均保留。

两个 `mcp-google-workspace-ro` / `mcp-google-workspace-University-ro` 必须是已注册、启用且
父代理可用的只读 server/toolset。白名单不会创建 server、放开父权限或填凭据；
如果当前父工具表没有它们，应停在失败关闭结果，由总控另行处理只读 server/父权限的准备，
不能靠取消白名单上线。父若只可用其中一个，交集只保留该一个，不会补另一个。
工具集名称含 `-ro` 不自动提供只读保证：对应 server 必须在 tools/list 和 tools/call
两侧执行既有 `GWS_READ_ONLY=1` 限制。它们也可能含 Drive/Calendar 读工具，
本补丁实现的是两组只读工具集白名单，而非 Gmail-only 过滤。

## 部署步骤（总控另行授权后执行，本包未执行）

以 `hermes` 用户操作源码和 profile；先结束活跃委派，在维护窗口完成备份、配置和一次重启，
避免进程在修改途中加载新旧混合模块。示例中的 `repo` 改为总控发布的代码目录：

```sh
# 在 hermes 用户 shell 中；default profile。如有 HERMES_HOME 覆盖须确认它确为 default。
repo=/path/to/assisthub
src="$HOME/.hermes/hermes-agent"
profile="$HOME/.hermes"
backup="$HOME/.hermes/dgp-backup-$(date +%Y%m%d-%H%M%S)"
mkdir -m 700 "$backup"
mkdir -p "$backup/tools"
cp -p "$profile/config.yaml" "$backup/config.yaml"
cp -p "$src/tools/delegate_tool.py" "$backup/tools/"
cp -p "$src/tools/delegate_tool_config.py" "$backup/tools/"
cp -p "$src/tools/delegate_tool_toolsets.py" "$backup/tools/"
if test -f "$profile/cache/mcp_schema_cache.json"; then
  cp -p "$profile/cache/mcp_schema_cache.json" "$backup/"
fi
printf '%s\n' "$backup"

PYTHONDONTWRITEBYTECODE=1 "$src/venv/bin/python" \
  "$repo/deploy/hermes/patch_hermes_delegation.py" "$src"
```

补丁非零退出则停止，不继续合并配置或重启；保留错误并核对版本。成功后：

1. 清 Python 缓存，仅三个受影响模块：删除 `$src/tools/__pycache__/delegate_tool.*.pyc`、
   `delegate_tool_config.*.pyc`、`delegate_tool_toolsets.*.pyc` 中实际存在的文件。
   清 MCP schema 缓存 `$profile/cache/mcp_schema_cache.json`（已备份）；重启后重新发现，
   不用旧 manifest 证明当前只读权限。不要删除整个 cache、数据库或会话。
2. 手动合并 YAML 片段；先保留原配置所有其他键，再追加 Feishu 的 delegation。
   保留系统提示词原文，在 `agent.system_prompt` 末尾**追加以下四行**，不覆盖人格或原规则：

   ```text
   多封邮件检索交给 delegate_task，按问题选择个人 Gmail 或 University 邮箱。
   子代理只返回至多八行：日期、发件人、主题、短结论和必要定位，不回传邮件全文。
   只有必须核对原文或引用时，主代理才打开所需的单封邮件。
   写信、回复、删除、改标签及其他写操作不委派；工具失败或无权限时明确说明，不绕过白名单。
   ```

3. 运行下节离线检查。确认已有 DeepSeek 凭据的变量为 `DEEPSEEK_API_KEY`，
   不把 key 写进片段；缺失时交总控/用户补到现有 hermes profile 的凭据位置，代理不代填。
4. 由已有服务管理权限的总控执行系统级服务重启及状态检查：

   ```sh
   systemctl restart hermes-gateway-7944f2ae
   systemctl is-active hermes-gateway-7944f2ae
   ```

   普通 hermes 用户无 systemctl 权限时，由有权的操作者完成该步；不用改权限或尝试 SSH。
   active 只证明进程启动，继续核对 default 的 Lark 连接与下面的验收。

## 离线验收与本包实测

```sh
PYTHONDONTWRITEBYTECODE=1 python3 deploy/hermes/test_patch_hermes_delegation.py -v
# 待部署机器上，使用完整安装源码，但仍只复制相关源码/测试，不复制 venv、Git 或 auth state：
PYTHONDONTWRITEBYTECODE=1 "$src/venv/bin/python" \
  "$repo/deploy/hermes/test_patch_hermes_delegation.py" --source-root "$src" -v
```

测试把源码复制到临时目录、打补丁、导入**打补丁副本**的 delegation/config/toolset 模块。
未提供的依赖用显式内存 stub 隔离；没有导入本机不同版本的 Hermes 实现，
socket connect 与 subprocess 都被禁止，没有 AIAgent 运行、MCP 进程或模型请求。
输出 offline fixture child toolsets/table，确认如下受限工具表：

| 父 fixture 工具集 | 子 fixture 工具集 / 工具表 |
| --- | --- |
| 两个只读邮箱 + 两个读写邮箱 + Binance + Core + hermes-feishu + delegation | 仅两个只读邮箱；`gmail_search_ro`、`gmail_get_ro`、`University_gmail_search_ro`、`University_gmail_get_ro` |

工具名是确定性测试 fixture，不是生产工具名或线上 tools/list 观测。用例还检查正常模型 registry
handler → delegate_task → 子构造的传参，并注入原生 Feishu、写邮箱、Binance/Core、递归委派工具，
确认构造后拒绝并关闭孩子。另覆盖空交集、坏 YAML、丢策略的 loader、解析异常、父 None 工具范围、
composite 交集、角色补回、部分 marker、幂等、最后文件缺锚点时所有文件不变。
未配置时与原版解析器逐项对比（48 组父范围/请求/角色/MCP 继承组合）。

本包 2026-09-30 实测：系统 Python 3.9 与本机 Hermes venv Python 3.11 上 13 个 DGP 用例通过。
同一测试运行还执行提供副本内原版 composite 的 3 个 unittest 用例，及 toolset_scope 的 2 个
原版 pytest 风格方法（由标准库 fixture 适配，无修改原版测试）。
两套 Python 均缺 pytest；尝试 venv `python -m pytest` 得到 `No module named pytest`，
完整上游 pytest 回归未运行，未联网安装。部分源码副本也不含上游完整依赖，不能称全套 Hermes 回归通过。

待部署机的第二条命令在已打补丁源码上做幂等检查，并与该来源的无白名单 legacy 函数比较；
本机提供副本则直接与未修改的原版函数比较。两者都不是生产模型、邮件访问或端点验收。

## 上线后一次只读查询（本包未执行）

总控部署后在 default/Lark 的新会话问一次明确邮箱/日期范围的只读问题，例如
“请交给子代理查个人 Gmail 最近三天的一项指定通知，只给短结论和定位”。
核对实际调用了 delegate_task、子模型路由及 thinking disabled、实际子工具表只含两个
允许 server 的读取工具；父可继续使用原有 Core/web/todo，不能仅看 YAML 就算通过。
检查子工具 trace 没有写 Gmail、Binance、GitHub、Core 写或原生 Feishu 工具，
摘要未包含全文；统计父子总 usage，不能仅凭短摘要声称节费。

重启后的 server manifest 和子工具表须与真实只读 server 的名单对应，不能把 offline fixture
或旧缓存当生产证据。不要实际发信、删信、改标签、交易来测试拒绝；负面路径已在离线注入验证。
若交集为空/读取失败，预期是明确拒绝、无孩子运行；不要改为 None 或移除白名单再试。

## 回滚与升级

回滚时先结束活跃委派，恢复**同一备份**的三个 tools 源码与 config.yaml；仅回滚当前部署
所加的四行规则及 delegation 平台项（如果备份后还有新配置，应按差异合并，不能覆盖新改动）。
清受影响 pyc 和 MCP schema 缓存，再由有权操作者重启同一服务、核对 Lark 与原工具表。
不要恢复数据库/会话，也不要在旧源码上单独保留 child_toolsets：旧版会忽略它并继承全部。
若只想停用新委派，先从 Feishu 工具表移除本次新增的 delegation；原版仍需保留时另行判断。

Hermes 升级会覆盖源码，**升级后需重新打补丁并跑离线验收**。锚点或替换内容变化时脚本拒绝，
由总控重新适配；在通过前禁用 default 的 delegation，不能相信残留配置键或 marker。
发布/合并到 GitHub 不表示已部署；本包不包含生产验收结论。
