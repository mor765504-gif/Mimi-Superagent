# 设计依据与核查范围

日期：2026-10-03。仓库源码/PR状态与供应商公开文档分开；没有在本次调用付费模型、登录学校、操作WorkBuddy或检查生产机。供应商文档变化不自动改变用户授权。

## 仓库依据

基线：`3d41aa005729659eca4bd26810cfd96d28e888ae`。核对PR #150已合并，四份Moodle指导不是新Gateway实现；#149保留，测试fixture缺口未由文档CI填平；#143已合并，设备/部署门仍独立。

- https://github.com/mor765504-gif/assisthub/pull/150
- https://github.com/mor765504-gif/assisthub/pull/149
- https://github.com/mor765504-gif/assisthub/pull/143
- https://github.com/mor765504-gif/assisthub/pull/144 （需启动时复核是否被#143覆盖；不自动处理）
- 根AGENTS、README、REPOSITORY、LEAN_CORE、计划索引与原Moodle四份指导。
- `deploy/hermes/secretary-school/config.sample.yaml`、`plugins/school_ingress/__init__.py`、`plugins/openrouter_web/provider.py`、`persona/profiles.json`。
- `adapters/research_export/mcp_server.py`、`adapters/public_research/README.md`、`adapters/intelligence/README.md`。
- `deploy/hermes/persona/evals/REPORT-2026-09-26-context.md`：合成小样本历史结果，不是本轮真实回放。

部分既有源码在`4109ec2c`读取；比较至当前基线的11个提交表明这些路径没有改变。产品目录/共享context操作须F0再定位，不能把不存在的`tools/context.py`当当前实现。

## 官方API资料

| 编号 | 原始来源 | 本次用途与访问边界 |
|---|---|---|
| B1 | https://www.alibabacloud.com/help/en/model-studio/get-api-key | key、workspace、scope；网页/检索正文可读；不是账户实测 |
| B2 | https://www.alibabacloud.com/help/en/model-studio/regions | region/endpoint/service deployment scope对应关系 |
| B3 | https://www.alibabacloud.com/help/en/model-studio/qwen-asr-api-reference | 同步Flash与filetrans异步分开；任务状态/结果链接/usage |
| B4 | https://www.alibabacloud.com/help/en/model-studio/qwen-vl-compatible-with-openai | vision兼容接口与按region选模型；示例列表有区域抄写不一致，必须用console+regional表核对 |
| B5 | https://www.alibabacloud.com/help/en/model-studio/qwen-omni | Omni不同代际/协议/输出能力；仅候选，不预认实际账户可用 |
| W1 | https://open.workbuddy.cn/en/docs/third-party-app | 官方英文索引可读：应用类别/审核/用户OAuth；直开不稳定，未账户验证 |
| W2 | https://open.workbuddy.cn/en/docs/openapi | 官方英文检索正文：localassistant/message、显式scope、permission_response限制；有效期描述有不一致，按返回expires_in处理 |
| H1 | https://github.com/NousResearch/hermes-agent/blob/main/website/docs/user-guide/features/memory.md | profile隔离、会话快照、原生记忆；并不证明当前安装commit有全部最新特性 |
| H2 | https://github.com/NousResearch/hermes-agent/blob/main/website/docs/user-guide/features/delegation.md | 原生委派；适配固定运行时版本 |
| T1 | https://docs.python.org/3/library/zoneinfo.html | IANA时区与DST，日期不从记忆猜测 |

OpenRouter可作现有接线基准；不沿用历史对话中“某exact checkpoint一定可调用”的未经复测结论。百炼商业API也不等于同名开源权重。费用、超时、区域限制、模型ID、支持模态都需在明确授权后的能力探测记录中固定。

## 社区方案的使用方式

Crawl4AI/Docling/yt-dlp等是采集与解析候选；S1–M4先在代表性样本验证许可证、兼容性与维护成本，再确定依赖版本。不为用开源而引入另一个Agent框架。Qwen开源权重、Reranker或全套自建向量服务不在本轮部署前置中。

评测机构/benchmark负责候选筛选，不提供本账户API等价性。正式选型必须绑定model版本、样本、输入预算、解析设置与失败记录；本指导不把先前聊天中的百分数作为工程验收阈值。

## 发布前再次对账

发布前main前进至`ecac1fede883354fa689d37597ba309b2f0d70cc`，合入PR #151（Lark安装器对经核对VPS源码的验证）。比较3d41aa→ecac1fed只涉及UI安装/测试、交付记录和索引/队列。本次文档提交以ecac1fed为parent，完整保留这些业务改动；索引保留“U5前置验证中，未部署”。本方案不把旧#143源码覆盖回去，D2/I0必须使用#151之后的当前实现。原3d41aa仍是Moodle指导的发布基线，不是要求回退的目标。
