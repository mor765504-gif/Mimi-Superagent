# Mimi-Superagent

> **公开发布已撤回（2026-11-03）。** 当前仓库已改为私有。上次发布未充分脱敏个人与运维信息，包含可达 Git 历史；不得直接重新公开本仓或所导入的历史。详见[隐私撤回报告](docs/PRIVACY-WITHDRAWAL.md)。

[English](README.md) · **简体中文**

## 认识秘秘

[原生前端进展与实测](docs/guide/NATIVE-FRONTEND-PROGRESS.md) · [功能清单](docs/guide/FRONTEND-INVENTORY.md) · [动效与布局清单](docs/guide/FRONTEND-MOTION-INVENTORY.md)

[图文功能与技术总览](docs/guide/OVERVIEW.zh-CN.md) · [English overview](docs/guide/OVERVIEW.en.md) · [完整集成路线](docs/guide/INTEGRATION-PLAN.md)

![秘秘总览设计预览](docs/guide/native-overview-zh.png)

当前为私有集成阶段。这是总览和界面方案，不代表全量生产验收完成。[中英交互预览](docs/guide/MIMI-PREVIEW.html)可从本地克隆打开；GitHub 默认显示 HTML 源码。


秘秘 Mimi 是一个个人 Agent 项目，由 AssistHub 业务后端、Hermes 集成和原生 HTML/CSS/JavaScript 网页界面组成。本仓当前以私有方式保存配套前后端完整源码及两边 Git 历史；公开版本尚未完成脱敏。

后端负责权威业务状态、权限、任务和回执；前端通过可信宿主连接 Core 与 Hermes。Hermes 本体仍是外部运行时依赖，本仓包含项目自有扩展、补丁与集成代码。

## 仓库结构

| 路径 | 内容 |
|---|---|
| [`backend/`](backend/) | Core、适配器、Hermes 扩展、attendance、finance、基础设施、部署源码、测试与历史文档 |
| [`frontend/`](frontend/) | 原生网页界面、Python 宿主适配层、契约、测试与既有证据 |
| [`tools/superagent.py`](tools/superagent.py) | 统一来源查询、准备、检查与显式启动入口 |
| [`tools/superagent/`](tools/superagent/) | 双源导入器及原始模板 |
| [`sources.lock.json`](sources.lock.json) | 固定源提交、源码树与导入来源 |
| [`docs/OPERATIONS.zh-CN.md`](docs/OPERATIONS.zh-CN.md) | 安装、配置、启动、日志、备份、更新与回滚 |
| [`docs/PUBLICATION.md`](docs/PUBLICATION.md) | 中英双语发布范围、实际验证和已知边界 |

## 快速开始

使用 macOS 或 Linux，安装 Git、**Python 3.11 及以上**、**Node.js 24+** 和 npm。基础前端构建使用 Node 内置工具，无须安装 npm 包。将 Python 依赖安装到独立环境：

```sh
git clone https://github.com/mor765504-gif/Mimi-Superagent.git
cd Mimi-Superagent
python3 --version  # 必须为 3.11+；必要时指定较新解释器。
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-convergence.txt
.venv/bin/python tools/superagent.py sources
.venv/bin/python tools/superagent.py prepare
.venv/bin/python tools/superagent.py check
```

`prepare` 建立 `frontend/.local/backend -> ../../backend`，遇到已有冲突路径会停止。`check` 依次运行前端 registry 构建、前端基础测试、真实 SQLite/Core 财务跨端契约测试；失败即退出，覆盖范围不是产品全部测试。

在独立终端启动临时本地样例：

```sh
MIMI_STATE=$(mktemp -d /tmp/mimi-fixture.XXXXXX)
.venv/bin/python tools/superagent.py fixture --state-root "$MIMI_STATE"
```

打开 [http://127.0.0.1:18260](http://127.0.0.1:18260)，用 **Ctrl+C** 停止。样例使用合成身份和外部服务替身，受保护接口需要本地测试会话。认证和状态处理见[运维指南](docs/OPERATIONS.zh-CN.md#本地样例与测试会话)。也可以自动启动、检查并停止临时样例：

```sh
.venv/bin/python tools/smoke_fixture.py
```

## 源码来源

| 组件 | 导入源提交 |
|---|---|
| AssistHub 后端 | `90d1adc2e885c0a6f62f27a57f31347ccaca0320` |
| Mimi UI 前端 | `bb351475eec57a0c4b0c72c74ff41acf2cf87722` |

首次发布完整保留两棵源码树的字节、可执行位和软链。导入提交以两个原提交作为 parent，保留 **1,840 个后端提交、268 个前端提交**。未合并分支及 PR 讨论继续保留在原仓，未机械合入本基线；当前克隆需要本私有仓库的访问权，无须另外访问原始来源仓。

```sh
.venv/bin/python tools/verify_sources.py
# 首次发布的完整相等检查；后续有意修改业务代码后可出现差异：
.venv/bin/python tools/verify_sources.py --exact
```

## 运行与验证范围

- 当前 HTTP 宿主监听 loopback 并校验 Host/Origin。GitHub 仓库公开后，应用不会自动开放公网访问。
- 真实服务需要可信宿主 factory、会话校验、明确配置的 Hermes 和 provider 绑定；`live` 是显式绑定入口，不是自动生产安装器。
- [根 CI](.github/workflows/paired-source.yml) 检查来源历史、迁移工具、配套基础测试和本地样例 HTTP 行为。两边源码目录内的旧工作流保持原样，不自动成为新仓根工作流。
- 完整功能联调、真实 provider、客户流程、公网域名发布及生产验收单独计量。本次公开不会扩大或重置历史已接受证据的范围。

使用[中文运维指南](docs/OPERATIONS.zh-CN.md)或 [English operations guide](docs/OPERATIONS.md)。原后端状态与具名部署记录由 [`backend/docs/program/NEXT.md`](backend/docs/program/NEXT.md) 索引；旧计划及组件 README 可能描述更早阶段。

## 许可与贡献

第三方 LICENSE/NOTICE 文件在原目录保留。本次未给整仓新增统一许可证；公开可见本身不等于新增使用许可，分发时应保留适用的组件声明。

修改使用独立 feature 分支/worktree 和 PR，先读 [`AGENTS.md`](AGENTS.md) 及相关组件规则。凭据、浏览器会话、私有运行数据库和备份放在 Git 之外。
