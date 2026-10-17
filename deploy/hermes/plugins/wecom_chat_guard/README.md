# WeCom 群聊工具守卫

`pre_tool_call` 从快照 API `gateway.session_context.get_session_env` 读取
`HERMES_SESSION_PLATFORM` / `HERMES_SESSION_CHAT_TYPE`，不信任模型参数里的会话信息。
WeCom group 只允许精确工具名白名单，默认 `web_search`、`web_extract`；其他工具返回
`action: block` 和“这个去私聊问我吧”提示。未知 WeCom 聊天类型或会话读取失败也拒绝。
WeCom dm 与明确标记的非 WeCom 平台正常放行；配置了 WeCom 的 profile 缺少平台上下文时拒绝调用，防止 ContextVar 丢失后被误判为非 WeCom。office 模板固定启用该要求；default 片段仅在 default 配置 WeCom 时启用。私聊身份仍由网关入口和 Core 守卫校验。

在 **default 与 wecom-office 两个 profile** 各自的 `plugins/wecom_chat_guard/`
安装本目录的 `__init__.py`、`plugin.yaml`，并把 `wecom_chat_guard` 加入各自
`plugins.enabled`。本包交付文件与配置片段，不在开发机安装或启用 profile。
default 的配置合并示例见 [default.config.fragment.yaml](default.config.fragment.yaml)，
先用 `../../wecom-office/render_config.py --profile default` 从非敏感 owner 环境变量渲染，
gateway 加载器不会自动展开该片段的平台占位符。
保留原有插件和私人工具，只追加守卫及对应入口策略；`group_policy: disabled` 是第一道防线，
即使误收到 group，守卫仍会拦截私人工具。

白名单配置位于 `plugins.entries.wecom_chat_guard.settings.public_tools`，使用工具名列表，
替换而非追加默认值。`[]` 拒绝所有群工具；非法类型及通配符配置也拒绝所有群工具。
仅宿主可编辑，绝不加入 terminal、文件、私人 MCP、记忆、委派或发送工具。
不做前缀或后缀匹配，`mcp_other_web_search` 不会借用 `web_search` 的许可。
修改配置后需让网关重新加载插件，运行中不缓存身份。

本钩子拦截工具调用，不拦截插件后台任务、自动记忆提取或普通文字回复。
office 模板不加载私人记忆提供者；default 的自动记忆隔离仍依赖入口拒绝 group，
不可据本包单测声称 `mimi_memory` 的所有后台路径已验证。

Core 保留 `assisthub_core.tools.feishu.is_allowed` 的旧三参数飞书调用。
可信入口调用 `is_allowed(userid, None, 'dm', platform='wecom')` 时，只接受宿主环境
`ASSISTHUB_WECOM_OWNER_USERID` 的单个精确 userid；群始终拒绝。
仓库目前没有产品调用点引用这个谓词；本包没有新增传输入口接线。

离线验证（仓库根目录）：

```sh
PYTHONDONTWRITEBYTECODE=1 ~/.hermes/hermes-agent/venv/bin/python -m unittest discover -s deploy/hermes/plugins/wecom_chat_guard/tests -v
```

并发会话测试读取只读 Hermes 快照的真实 ContextVar 实现，可用 `HERMES_SOURCE_ROOT`
指定快照目录；缺失时明确 skip，其余策略测试不依赖 Hermes 安装。
