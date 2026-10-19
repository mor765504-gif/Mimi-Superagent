# default 的 P34 可信入口插件

仅处理 `default` profile 的 `public-research` / `ebook-acquire` 精确 MCP 工具；
frugal 继续由既有机票插件处理，本包不修改它。工具名通过当前 Hermes
`mcp_prefixed_tool_name` 计算；认证身份仅来自当前 gateway session API。

插件在 `pre_llm_call` 登记事件证据，在 `pre_tool_call` 移除模型伪造的
`request_key` / `_host_ingress`，通过宿主签发绑定工具、参数、事件、期限的
capability。Core 落库 receipt 只证明证据接收，不能替代授权。

完整配置、安装 shim、专用 env、私有状态、接口与回退见
[宿主 README](../../../../adapters/p34_host/README.md)。后续部署另行授权后，
让 gateway 能 import 审查后的完整侧车 package，按实际 Hermes 版本安装并
在 default 的 PluginManager 配置中启用本插件；仅复制目录不代表已启用。
`ASSISTHUB_CORE_SOCKET` 是 gateway 使用的受信安装路径，不能提供当前事件身份。
MCP launcher 仅透传宿主 README 所列的四个选路变量，不继承 session 身份环境；子进程从启动参数取得 socket 路径。

企业微信 owner 在本插件由 `agent.secret_scope.get_secret('ASSISTHUB_WECOM_OWNER_USERID')`
取得，在宿主/侧车与 outbox consumer 由各进程 `os.environ` 取得；三处必须为同一 userid。
secret scope 与宿主环境不一致时，两层 sender 绑定检查无法同时通过，保持 fail closed，
不登记 turn、不签发 capability；G2 边界测试覆盖两个方向的不一致与缺值，以及一致时正常通行。
企业微信 DM chatid 必须另外显式配置为宿主 JSON `wecom_chat_id`、环境
`ASSISTHUB_WECOM_CHAT_ID` 或显式 binding 的 `chat_id`；总控从线上日志提供准确值，
不能用 owner userid 猜测或自动回退。详见宿主 README。

Core v16 的 service-key authenticated identity/register/authorize 接口已接入。仅当前绑定 ContextVars 有效；ambient session env 不提供身份。生产需实际 default owner/chat、匹配 Core/host key 和侧车安装；未配置保持拒绝。宿主按受信渠道绑定校验平台、sender、chat、default profile 与私聊类型，再映射至唯一 Core default 身份；Core 不接收企业微信身份字段。停止飞书时移除其渠道绑定，保留 Core 规范映射。
本地测试使用假 Hermes session/helper 与真实 Core 协议 fixture；另有实际 Hermes 源码 session/helper 与真实 AF_UNIX 测试；仍未验证生产 PluginManager、入站 admission 或手机收件。
后续验收须检查插件确实启用、本轮入站身份绑定、跨 owner/chat/profile 拒绝、
跨进程 capability 核验及取消；不会因为目录和离线测试通过就标为 live。

主窗口 `/stop` 使用同一 [定点 native 补丁](../../patch_hermes_school_stop.py)，marker 为 `assisthub-native-stop-v2`，仅固定 school/default。native admission + 原有 slash access 通过后，default 分支在命令消费前读取当前 native session 的 running `turn.event` 快照，并核对目标 native session key。插件 `pre_command` 检查当前 stop 与活动 event 的 profile/platform/sender/chat 一致，再由固定 Core/host mapping 验证身份，调用 `IngressBridge.cancel` 写入该**已登记单一事件**的持久取消。没有 native 活动事件、idle、其它 thread/session、未登记或错误身份时不取消；不扫描历史、不接受模型/ambient ID，不取消 school broker。native MCP interrupt 本身没有该 Core 写入桥。

stop id 先做进程内 bounded claim（128 条、300 秒），重复/并发不会重新选择后续新 turn；idle stop 重放也不取消随后启动的活动。该去重不承诺跨 gateway 重启 exactly-once。IPC 未确认不自动重试；Core timeout 为 2 秒、整个 observer 等待上限 2.5 秒，native stop 继续。Core 已持久取消的 turn 通过业务事务 commit fence 拒绝晚到结果，同时保留 usage/既有发送恢复。

安装需要升级共享 native 补丁到 v2（脚本可从完整 v1 幂等升级、拒绝半补丁），同时更新 default 和 school 的插件代码与 manifest：default 实际注册 pre_llm/pre_tool/pre_command 三项，school 四项。主窗口运行源码必须包含 v2；仅给 school 的独立副本打补丁不能接通主窗口 stop。操作员须另对主窗口实际运行的受保护源码路径安装并重启该 gateway；本包没有修改已安装或生产 Hermes。

2026-10-11 MTS-1：default 且 `terminal.backend=mimi_sandbox` 时，`pre_llm_call` 追加主窗口隔离终端、文件回传和邮件无附件能力说明；文本从本包部署的 `terminal-sandbox-capability.md` 读取。保留可信入口登记、失败拒绝和 stop 逻辑，未改共享人物卡。部署与回滚见 [隔离终端说明](../../terminal-sandbox/README.md)。
