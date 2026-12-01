# AssistHub · Mimi

AssistHub 是秘秘的私有研发与集成仓：Core 保存业务状态、权限、任务和回执，Hermes 承接对话与工具编排，前端提供产品交互。已有能力、验收范围和运行版本从 [NEXT](docs/program/NEXT.md) 查证；目录存在不代表功能已上线。

用户与产品从本页进入；工程人员遵循 [AGENTS](AGENTS.md)。产品领域边界见 [Lean Core](docs/architecture/LEAN_CORE.md)，原始需求见 [AH-001…AH-112](docs/architecture/CAPABILITY_COVERAGE.md)。原仓库归并说明及来源回执保留在[带日期的原文归档](docs/history/guidance-20261111/original/REPOSITORY-MODEL.md)，不再另设活跃主指南。

## 开发目录与发布布局

| 路径 | 用途 |
|---|---|
| `core/`、`adapters/`、`deploy/` | 开发根后端：状态、连接器、运行时扩展和安装工具 |
| `frontend/` | 唯一产品前端；与开发根后端配对 |
| `mac/` | Mac 宿主与平台集成 |
| `attendance/`、`finance/`、`infra/`、`ops/`、`sre/` | 教育、金融、网络与运维组件；各自权限及运行范围独立 |
| `evals/jeon_eval/` | 从原研究路径收敛迁入的评测集（保留原始评估样本与协议） |
| `docs/history/retirement-20261129/` | 已从活跃工作树安全退役的原 `incoming/`、`research/`、`projects/`、`materials/` 归档定位索引（[ARCHIVE_LOCATOR_INDEX](docs/history/retirement-20261129/ARCHIVE_LOCATOR_INDEX.json)），可通过原私有仓与固定历史提交按需恢复 |
| `docs/` | 架构、NEXT、计划、报告与历史证据 |

日常开发在本仓进行，固定候选经验证和脱敏导出到 [Mimi-Superagent](https://github.com/mor765504-gif/Mimi-Superagent)。发布配对布局可使用 `backend/` + `frontend/`；其中 `backend/` 映射本仓根后端，不要求开发仓再复制一个 `backend/`。记录配对源码版本和布局映射，区分源码整合、安装包验收和部署。当前交付及下一步由 NEXT 维护。

## 在 Mimi 网页里操作浏览器

在 Apple Silicon Mac 上，Mimi 的本地 Web 服务通过 Lima 连接隔离的 Debian 浏览器环境。首次创建环境时安装 WPE WebKit 2.54.x 和配套的 WebDriver。从本仓根目录运行以下命令：

```sh
limactl start deploy/lima/mimi-v18-guest.yaml
```

已有同名虚拟机时，先确认其原生 Linux 用户环境装有该版本。也可用 `limactl start --name=mimi-wpe-web deploy/lima/mimi-v18-guest.yaml` 单独创建实例，然后在启动 Mimi 服务时设置 `MIMI_WPE_LIMA_INSTANCE=mimi-wpe-web`。首次下载系统镜像及安装软件包需要联网。浏览器使用独立的临时配置，模板不挂载宿主目录。

用浏览器访问本机 Mimi 服务的 `/login`，输入该实例的本地密码，进入会话后即可用自然语言指挥浏览器。例如，请秘秘打开指定网页，点击一个按钮，再读回页面显示的结果。

## 本地开发检查

从仓库根运行 Core 检查（按变更选择相关子集）：

```sh
cd core
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -t .
```

UI26 的隔离 fixture 入口在 `frontend/tools/run-ui26.py`。安装 `frontend/requirements.txt` 到所选 Python 3.11+ 环境后，从仓库根显式指定开发后端和独立状态目录：

```sh
python3.11 frontend/tools/run-ui26.py \
  --backend . \
  --state-root .local/ui26-demo \
  --factory frontend/tests/integration/ui26/isolated_host.py \
  --test-config --port 18261
```

该入口启动隔离 Core 与 UI，`--test-config` 明确使用外部协议 fixture；它不证明原生网关、真实模型或生产链通过。命令依据现有入口与参数给出；本次指南整理没有运行产品测试。原生安装/宿主操作请读 [CLI 组件说明](deploy/mimi_cli/README.md)，不要把 fixture 启动当成安装或部署。

更多资料：[计划](docs/plans/README.md)、[研究报告](docs/reports/README.md)、[历史](docs/history/README.md)。历史验收、许可证、研究与原始来源保留其日期、版本及断言范围。
