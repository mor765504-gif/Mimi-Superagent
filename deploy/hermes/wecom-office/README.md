# wecom-office：群聊秘书小姐

本目录是隔离 profile 的部署模板，尚未部署。只接允许群的文字 @ 消息，禁用 DM；
仅开启 Hermes `web` 工具集（快照中为 `web_search`、`web_extract`），无私人 MCP，
关闭个人记忆和用户画像；会话文件留在独立 profile，不能与 default 共享或做符号链接。
[SOUL.office.md](SOUL.office.md) 派生自 `../SOUL.md` 的公开协同边界、语气与事实底线，
不复制私人关系、私人示例、自动邀请或运维权限。private 的 `persona/card.json` 不变。

## 部署时创建（由集成/部署包执行，本包不运行）

1. 在网关未接入新 profile 时创建空 profile：
   `hermes profile create wecom-office --no-skills --no-alias`。
   **不要 clone default**：clone 会带入私人人设、记忆和配置。多路网关会自动发现新 profile，
   凭据应在文件检查完成后才由用户放入，避免半配置的机器人提前上线。
2. 找到该 Hermes 根目录下的 `profiles/wecom-office/`。将本目录
   `SOUL.office.md` 安装为 `SOUL.md`；配置按第 4 步渲染为 `config.yaml`，不要直接安装含占位符的模板。
   独立配置模型与公开检索服务；只复用获准的模型连接参数，不复制 default 的整个配置或 `.env`。
3. 将 `../plugins/wecom_chat_guard/{__init__.py,plugin.yaml}` 安装到新 profile 的
   `plugins/wecom_chat_guard/`。模板已启用插件；不要额外安装 `mimi_memory`、`mimi_tavern`
   或加载私人角色卡。不创建共享 memory/session/skills 目录。
4. 用户在服务器提供 bot B 的 `/etc/assisthub-core/wecom-office.env`，变量仅为
   `WECOM_BOT_ID`、`WECOM_SECRET` 和 `ASSISTHUB_WECOM_GROUP_CHAT_IDS`（逗号分隔 chatid）。
   部署包负责按 profile 作用域加载适配器凭据，不能在多路网关进程中用 bot B 凭据覆盖 bot A。
   **快照的 gateway 配置加载器直接读取 YAML，不展开平台字段中的 `${VAR}`**（与 CLI 配置加载器不同）。
   部署程序应只把上述非敏感 group 变量传给 `python render_config.py`，检查退出码为 0 后将标准输出
   原子安装为 profile 的 `config.yaml`。渲染器从环境读取 chatid，写成具体 YAML 列表，拒绝空值、
   通配符、带平台前缀及未展开占位符；不读取 bot 凭据。不要直接重定向覆盖有效配置后才检查失败。
   修改环境 allowlist 后必须重新渲染。实际 userid/chatid 仅留在部署主机，不回填 Git 模板。
5. 同时按 [守卫说明](../plugins/wecom_chat_guard/README.md) 在 default 安装插件，
   用同一渲染器的 `--profile default` 从 `ASSISTHUB_WECOM_OWNER_USERID` 生成
   [配置片段](../plugins/wecom_chat_guard/default.config.fragment.yaml) 的具体 owner 列表，
   再合并到 default，保留原启用插件，不以片段替换整个配置。
   default 只允许 owner DM，禁用 group；两边 `tool_progress` 都用字符串 `"off"`。
6. 部署包检查最终配置、插件加载状态、独立存储及 bot/profile 映射后，使用原有的多路网关，
   不为同一机器人启动第二条长连接。凭据、服务管理与上线操作不属于本包。

## 离线检查与上线待验

```sh
PYTHONDONTWRITEBYTECODE=1 ~/.hermes/hermes-agent/venv/bin/python -m unittest discover -s deploy/hermes/wecom-office/tests -v
```

上线后仍须在实际客户端确认：允许群内 @ 公开问题正常回答；私人问题引导到私人秘秘；
非允许群拒收；其他人私聊 bot B 无响应；default 不在群内响应；回复不显示工具进度；
两边无会话/记忆串用。本包没有声称完成这些生产验收。

回滚：集成时可整体移除新 profile 模板和插件，并恢复部署前备份的各 profile 配置；
不删除任何实际 profile 会话或记忆。Core 恢复本包前两个文件即可恢复原飞书谓词。
