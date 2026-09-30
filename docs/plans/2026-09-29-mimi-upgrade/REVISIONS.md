# 方案修订记录（施工中，用户决定）

## 2026-09-30

1. **运行时模型改走 OpenRouter**（覆盖 CONTROL.md §2 “不以 OpenRouter 作为本轮生产主链”、EXECUTION.md §3 的 OpenAI 直连）。原因：OpenAI 直购 token 的付款要求用户无法满足。P2 client 为 OpenAI 兼容 Chat Completions，key `OPENROUTER_API_KEY`（VPS `/etc/assisthub-core/luna.env`），模型为配置项 `LUNA_MODEL`；仍禁止自动路由/fallback 模型。
2. **gpt-6-luna 在当前香港 VPS 不可用**：OpenRouter 返回 region 403；经代理则判为违反供应商条款。不使用代理绕地区。`LUNA_MODEL` 暂为 `deepseek/deepseek-v4-flash`；换到受支持地区出口后只改配置即可切回。
3. **秘秘 Hermes 五个 profile 的 DeepSeek 底座改走 OpenRouter**：`provider: openrouter`、`deepseek/deepseek-v4-flash`，`provider_routing.models` 固定上游 gmicloud→deepinfra→streamlake、排除 fp4/低可用上游、`data_collection: deny`。已在生产生效（见 P1 以外的运行记录）；回滚为各 profile `config.yaml.bak-openrouter-20260930T022142` 与保留的 `DEEPSEEK_API_KEY`。
4. **并行施工**（覆盖 CONTROL.md §7.1 “一个活跃写代码 worker”）：见 COORDINATION.md。迁移号由总控集成时统一分配，结果 v9 订阅、v10 公网调查、v11 电子书资源、v12 学习、v13 技能发布、v14 机票活动候选。
5. **INT-2 契约裁决**：模型输出永不构造可信材料/来源（P7 本轮只接条款抽取，公开活动发现待 P3 真实搜索与宿主抓取桥接）；P7 结果追加 diagnostics；P2 schema 支持 strict 兼容的 `[T, "null"]`；P3 公网搜索/抓取作为宿主只读本地工具计入 `local_calls`，不使用 OpenRouter web 插件。
6. **Luna 通道现状**：OpenRouter 账号被限制使用闭源模型（账号级，已提交申诉，待回复）。P2 新增 Azure OpenAI v1 通道（`LUNA_PROVIDER=azure`，凭据 `/etc/assisthub-core/azure.env`，`LUNA_MODEL` 为部署名）。Azure 学生订阅已建资源（Japan East），但 gpt-6-luna 配额为 0，未部署任何模型；需要按量付费订阅或配额申请才能使用。生产 `LUNA_MODEL` 仍为 `deepseek/deepseek-v4-flash`。
