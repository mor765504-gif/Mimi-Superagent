# 本次仓库整理的核查范围

2026-11-04；文档与设计整理，不是产品隔离验收。

## 直接读取的依据

固定基线均为汇总仓 `7ed2a2ecfa87fd874e339b324308dfe3127ca04a`，下列路径相对仓根：

| 路径或对象 | 支持什么 |
|---|---|
| `AGENTS.md`、`README.md`、根树与 docs 树 | 当前目录、原工作入口、私有发布边界；新增文件不覆盖现有文档 |
| `frontend/docs/worklines/index.json` | 30 条 lines、11 条 direct_reuse、原 owner 与不同数量口径 |
| `frontend/tools/build-feature-registry.mjs` | 构建器已生成动态 import 项 |
| `frontend/web/shell/main.js` | 启动遍历挂载全部 registry 项，之后启动企业 producer |
| `frontend/web/shell/runtime.js` | 全局 dispose、共享 action 与 prototype 包装；未见独立 unmount 接口 |
| `backend/core/assisthub_core/tools/mcp_server.py` 的已读首段 | 现有薄代理、工具集合及可选能力检查；不代表全部工具逐条完成审阅 |
| `backend/adapters/mimi_desk/mcp_server.py` 的已读首段 | 委派已有明确 default/WeCom 私聊来源限制 |
| 精确文件名筛选 | 代码搜索返回 27 项，其中 19 个产品 MCP 入口及 8 个测试/支持文件；不涵盖所有外部服务器或工具 |
| PR #350 的元信息与旧清单 | 存在五态生成器路线；当前未合并且冲突，旧快照不代表现网 |
| PR #4 的元信息 | 在途设计与未提交 live-host 工作需要避让；本次未直接访问本地改动 |

复现来源入口：[固定主线](https://github.com/mor765504-gif/Mimi-Superagent/tree/7ed2a2ecfa87fd874e339b324308dfe3127ca04a)、[PR #350](https://github.com/mor765504-gif/assisthub/pull/350)、[PR #4](https://github.com/mor765504-gif/Mimi-Superagent/pull/4)。代码搜索结果按精确文件名及产品路径筛选，不能把测试文件当服务。

[MCP 2025-03-26 tools](https://modelcontextprotocol.io/specification/2025-03-26/server/tools) 用于核对 tools/list、tools/call、list_changed 与工具注解的协议含义。现有 Core 声明该版本；本设计不自动升级协议，不认为协议本身提供沙箱。

## 本次本地检查

对四份新文档执行 UTF-8、JSON 解析、唯一 ID/路径、19/30/11/41 数量、Uxx/I0 归属、领域引用、加载枚举、设计状态以及新文档相互链接检查。检查程序只读取本次新文件，不启动产品、读取用户数据或接触生产服务。结果见本 PR 提交时的检查记录。

本次没有执行 MCP 真实调用、权限反例、前端构建/浏览器、用户旅程、性能压测或部署。没有测量减少的 JS、工具 token、延迟或资源占用。设计中的这些项目均为待实施、待验收。

## 变更边界

仅新增 `REPOSITORY.md`、具名设计稿、`function-map.json` 和本说明。未移动或删除目录，未改 README、源码、工作流、原功能索引、原验收、原运行台账、人设、密钥及线上配置。

源文件归属表不被产品消费。其 domains 和 load 字段是提议，不代表授权，也不表示代码已经隔离。若未来将它转成运行配置，须经过明确设计决定、对应权限实现与测试，不能直接 import 后视为生效。

回退本次提交只撤销这些文档，不回退业务状态、旧功能或生产部署。合并本 PR 也只合入设计与导航，不产生运行效果。
