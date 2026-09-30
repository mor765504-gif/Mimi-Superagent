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
MCP launcher 仍不继承 gateway env，子进程从启动参数取得 socket 路径。

当前 **BLOCKED_CORE**：缺少实时核验 Core default owner/chat/profile 的可信接口，
默认插件拒绝签发工具 capability，factory 拒绝全部工具调用；discovery 不等于
可以执行。不要配置恒等 verifier 或用静态 JSON 肯定授权。身份形态若不一致，
保留 `BLOCKED_ID_MAPPING`，由后续受审查的映射包处理。

本地测试使用假 Hermes session/helper 与真实 Core 协议 fixture；当前解释器
没有原生 Hermes 模块，未验证实际 PluginManager、入站 admission 或手机收件。
后续验收须检查插件确实启用、本轮入站身份绑定、跨 owner/chat/profile 拒绝、
跨进程 capability 核验及取消；不会因为目录和离线测试通过就标为 live。
