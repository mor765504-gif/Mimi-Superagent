# Mimi-Superagent

秘秘 Mimi 的前后端配套源码入口。`backend/` 保存 AssistHub Core、适配器和宿主代码，`frontend/` 保存原生 HTML/CSS/JavaScript 界面及 Python 适配层。前端通过可信宿主组合 Core/Hermes；业务状态仍由原后端管理。

导入时保留两个来源提交的历史，准确来源由 `sources.lock.json` 记录。根目录工具不修改前后端业务逻辑。

| 来源 | 初始导入提交 |
| --- | --- |
| `mor765504-gif/assisthub` | `90d1adc2e885c0a6f62f27a57f31347ccaca0320` |
| `mor765504-gif/mimi-ui-integration-lab` | `bb351475eec57a0c4b0c72c74ff41acf2cf87722` |

准备 Python 3.11+、Node.js 和 npm。只需运行已有测试时，使用独立 Python 环境：

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-convergence.txt
.venv/bin/python tools/superagent.py sources
.venv/bin/python tools/superagent.py prepare
.venv/bin/python tools/superagent.py check
```

`prepare` 建立 `frontend/.local/backend -> ../../backend`，保留已有用户路径并在冲突时停止。`check` 依次运行前端 registry 构建、`npm test`、真实 SQLite/Core 的 D03 金融跨边界检查，任一步失败就返回非零退出码。它不包含全部产品测试；更多入口见两个子项目文档。

显式启动本地样例组合：

```sh
.venv/bin/python tools/superagent.py fixture --state-root /tmp/mimi-fixture-new
```

此模式通过原 `frontend/tools/run-ui26.py` 创建隔离状态，使用合成身份与 Hermes/外部协议替身。浏览器入口为 `http://127.0.0.1:18260`；受保护接口仍需要 fixture 的测试会话，普通访问不自动获得授权。它不是可用生产服务的证明。

接真实服务必须提供用户选定的可信 factory；不会默认使用 fixture：

```sh
.venv/bin/python tools/superagent.py live \
  --factory /absolute/path/to/trusted_host.py \
  --state-root /tmp/mimi-host-new
```

factory 导出 `build(core_host, root, state_root)`，并提供身份、会话、Core/Hermes 能力绑定。此命令仍复用原隔离启动器，不启动生产 gateway、消费者或调度器。正式宿主接入已有 CoreServiceHost 应使用 `frontend/server/shared/ui26_host.py:create_application`，保持既有单一业务权威。

当前仍有未闭合项：

- **生产 API 调度：UNVERIFIED。** 本次源码收敛不证明生产调度入口或实际投递已接通。
- **公开域名适配：未完成。** 当前 HTTP 宿主保持 loopback 和严格 Host/Origin 检查，公开访问需要单独设计部署适配。
- **Hermes 外部依赖：需显式配置与验证。** 本仓不能替代选定版本的 Hermes runtime、对应补丁、宿主身份和实际服务凭据。
- 新配套候选的测试回执、真实账号行为与生产验收分别记录；历史报告中的旧候选通过不能代替当前候选实测。

根工具自身可独立验证，使用临时源码壳和参数记录，不会启动产品服务：

```sh
python3 -m unittest discover -s tests -p 'test_superagent.py' -v
```
