# V17M · Migration matrix

状态：候选范围及实施映射，不是已经发现的本机清单。实际范围由 W02 在获准宿主中盘点；当前会话中能看到连接器、此前讨论过的项目和机器上已安装/已使用对象是不同集合。不可把品牌名称当已连接。先查原安装、版本、作用域、是否真实使用；所有缺口保留，不因无法验证移出覆盖率分母。

| 对象 | 迁移办法 | 责任 |
|---|---|---|
| Codex、Claude Code、Gemini CLI 等实际 Agent；OAR 支持的运行时 | 原生 executable/profile/session refs，经现有 Orchestration 执行；真实能力探测；不重写原 Harness | W02/W03 |
| GPT/Claude/Gemini/DeepSeek/本地 MLX/Jeon 等实际模型配置 | 现有 Hermes provider/profile/路由；不将模型与 Agent 混为一谈，不默认转移订阅或 token | W02/W03 |
| Gmail、Drive、Calendar、Contacts、Outlook、Notion、GitHub、Neon、Adobe、Canva、Zotero 等候选应用 | 先实际盘点、官方/兼容 MCP 优先，受支持 API 适配，原生应用 UI 或 GUI 作为有记录的替代；重新授权原账号，不使用平台私有凭据 | W01/W02 |
| 本机/远程 MCP | stdio/HTTP，保持 provider/server/tool 原名、scope、version、认证及运行 owner；去重仅在身份/账户/配置/状态相容时 | W01/W02 |
| DSH/Cordis 插件 | V17P pinned 上游与兼容宿主、安装器/生命周期；非测试通过的兼容范围明确列缺口 | W01 |
| Skills、项目配置、AGENTS/CLAUDE 等原始指令 | 非敏感可导出配置与受许可文件，原脚本/依赖/作用域保留；默认不执行导入脚本；VNext18 起 Agent 工作环境迁移与增量同步复用固定版本上游 **Hermes Agent Importers**（实测 OpenClaw/Claude Code/Codex/Cursor/Grok Bot 等真实支持范围，`PLANNED / NOT_RUN`） | W02/W03 |
| 原项目、历史与长期偏好 | 材料引用、授权导出、时间和版本、来源及用户修订；会话恢复与历史文件导入分开；仅稳定获准偏好进入现有 memory；VNext18 起 ChatGPT/Claude 历史复用 **LibreChat** 原生解析器、Gemini 补 **Google Takeout** 解析器、快速记忆导入做文本提取与分类；去重/回滚由本 V17M 承担；**四向去向**：导入对话→`Chat History`、附件→`Library`（DSH 预览）、长期记忆→`Memory Management`（Mimi 四层记忆，单库无第二 DB）、Skills/MCP→`Capability Center`；**入口约束**：规范主入口 `Settings > Personalization > Import and Migration`（排序 `Custom Instructions` → `Memory` → `Import and Migration`〔副标题 `ChatGPT, Claude, Gemini and other agents`〕 → `Interaction Preferences`）+ 仅两个快捷入口（首次启动模型/执行环境配置后、记忆管理「导入现有记忆」），三入口复用同一组件并**废止单独「数据管理」入口**；能力中心与资料库禁止设导入入口，不新增一级导航，不改冻结 R2 布局（`PLANNED / NOT_IMPLEMENTED / NOT_RUN`） | W02/W04/W10 |
| 持续委托 | 原触发器/周期/条件/期限/最近状态映射现有任务；明确唯一 scheduler owner，迁移计划不得自动启用重复执行 | W02/W03/C0 |
| GenUI、文件、研究记录 | 原生组件与可读投影，真实引用/版本、普通续问、后续委派 | W04–W07 |
| 学习/脑爆 | 共用现有主对话、上下文和工具；教学证据与探索分支各自业务语义 | W09/W10 |

静态盘点行建议字段：source client/host、item kind/name/version、project/profile/scope、provider/connection、capability/actions、auth requirement（只记录安全引用/需要重授权）、migration method、observed state、target binding、actual task/evidence、blocker、rollback。含敏感信息的盘点只保存在实际受权私有宿主，不写入共享 Git、不采集无关数据。导入前生成差异计划并由用户确认；不改原客户端、不静默安装或自动执行未知插件。

## 研究与实现参照（不作为生产依赖清单）

- [DeepTutor](https://github.com/HKUDS/DeepTutor)：共享 runtime、mastery mode、材料和学习状态；Apache 2.0（复用前核定 commit/license/dependency）。拆契约和部件，不移植整站。W09/W10。
- [OpenTutor](https://github.com/zijinz456/OpenTutor)：卡点后增加帮助和直接讲解；MIT（固定版本复核）。启发式英文路由不当经过验证的中文负荷量表。W09。
- [ExploreSelf](https://github.com/naver-ai/exploreself-monorepo)：用户主题/原话/分支；独立许可文本仍待核验，先借行为，不直接复制未确认许可代码。W10。
- [GATE](https://github.com/alextamkin/generative-elicitation)：问题简短、非重复、有新增信息；实验限制反问，不能照搬交互。W10。
- [CoQuest](https://github.com/yiren-liu/coquest)：方向比较、回访；不强制复杂树图。W10。
- [ai-apps-tracker 固定快照](https://github.com/wavedevgit/ai-apps-tracker/blob/371478a25b1be796a5eccf2e51467d0ccd3fc43d/data/chatgpt/src/chunks/646436.4090e74317.js)：公开客户端归档中消息关联 root snapshot 进入请求的研究观察；没有服务端处理证据，不据此推断模型获得内容。W04/W05。
- [IntelligenceUI 捕获说明](https://github.com/Marc0Guo/IntelligenceUI/blob/ded0d5e033f2be02ef01de64abeaff417e36a994/README.md)：未登录页面捕获与作者重建组件库是不同对象；原生分发模块提示结构、数据、异步结果与动作的分离思路。W06/W07。
- [现有前端组件](https://github.com/mor765504-gif/assisthub/blob/3c6a60665c67e96920abe18450517de72cb87886/frontend/web/shared/genui/catalog.js)、[图标 manifest](https://github.com/mor765504-gif/assisthub/blob/3c6a60665c67e96920abe18450517de72cb87886/frontend/web/assets/icons/manifest.json)、[Mimi 素材](https://github.com/mor765504-gif/assisthub/blob/3c6a60665c67e96920abe18450517de72cb87886/frontend/web/assets/mimi/manifest.json)：优先复用现有资产，保留许可/来源。不得以闭源分发代码的可访问性推断可再分发许可；只按可观察机制独立实现。
