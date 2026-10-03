# API接入位置与授权时序

本文件固定边界与时机。实际key、区域、预算和用户账号必须由用户在相应门提供，不猜值、不把未授权填成已就绪。本次只查公开文档，没有调付费API或登录私人账户。

## 1. API放哪里

| 能力 | 实现/接入位置（新增项为计划） | 调用者与凭据可见范围 |
|---|---|---|
| DS主对话 | 现有Hermes provider配置 | 维持现有用户选择，不因扩张改默认模型 |
| Qwen ASR/VL/OCR/可选Omni | `adapters/multimodal/providers/bailian.py`；M2统一客户端 | 多模态adapter；DS只提交material_ref与问题 |
| 搜索 | `adapters/search_evidence/providers/`；桥接既有WebAdapter/Hermes web | 保留当前OpenRouter；直连Exa/Perplexity选配，不让key进入prompt |
| 正文与文档解析 | `adapters/search_evidence/extract.py`、`adapters/multimodal/documents.py` | 本地读取已授权原件优先；远端提取单独权限 |
| Moodle | `attendance/moodle/gateway/`；`adapters/moodle_gateway/`调用固定JSONL操作 | 只有gateway读取Moodle应用会话；模型/搜索无cookie |
| WorkBuddy | `adapters/workbuddy/`，I0接Core ActionRequest/job | host持OAuth；发任务为可改变外部状态的调用 |
| 使用记录 | 既有UsageSink/Core | 按attempt记录，不拷贝聊天内容，不把subscription计为零 |
| 部署/出站策略 | I0的host-owned配置与已有secret loader | 限定服务身份读取，不建立模型可写的key管理工具 |

建议部署私有位置（尚未创建）：`/etc/assisthub-providers/bailian.env`、`search.env`、`workbuddy.env`；refreshable WorkBuddy凭据使用受限`/var/lib/assisthub-providers/workbuddy/`。目录仅服务属主可读，文件0600或等价凭据设施。测试环境在仓库外等价私有路径，不复制生产env。

Moodle会话沿用G1宿主路径；不另拷贝Okta/MFA材料。原有Anthropic/Codex刷新文件的owner/锁保持，不把工程CLI登录与运行时研究登录混用。

## 2. 百炼配置与协议

宿主绑定：`provider, region, workspace_id, openai_base_url, dashscope_base_url, allowed_model_ids, credential_ref, data_policy, budget_ref`。key变量采用`DASHSCOPE_API_KEY`；应用使用完整host配置，不根据模型名推导区域。OpenAI兼容URL以`/compatible-mode/v1`为SDK基址；异步DashScope用文档的区域endpoint。

候选调用：
- 图片/截图：Qwen-VL，初试可选择账户实际提供的`qwen3-vl-flash`或`qwen3-vl-plus`，固定实测版本；不把它与开源8B视作同模型。
- 音频短文件：`qwen3-asr-flash`同步接口；系统字段仅带必要术语/背景，不拿来放秘秘人格。
- 长转写：`qwen3-asr-flash-filetrans`，只用DashScope异步。提交`/api/v1/services/audio/asr/transcription`，异步头，保存task_id，按当前官方查询接口轮询并取回结果。
- OCR：账户实际开放的Qwen-OCR型号；没有则本地native parser+视觉对照，不假称PaddleOCR/MinerU是百炼上的同款API。
- Omni：只作可选音视频联合理解实验；以区域实际列表选择模型及chat/responses协议，不能把不同协议payload混用，不沿用过期文档的stream或时长假设。

官方文档确认按region分key/endpoint/model list；workspace配置还可能决定具体服务部署范围。用户需选择实际数据处理范围，不把“新加坡入口”自动等同“所有处理均只在新加坡”。授权前核对vendor数据政策与retention；无法核查的私人材料不得先发。

模型ID/返回usage/时长与文件上限/时间戳能力/价格必须在AUTH-2锁定为provider capability记录。早前对话的OpenRouter exact route、模型榜单与价格不作为已验证配置。检测选中ID不存在/权限不足，返回能力缺口，不自动换更贵或不同地区。

长文件临时托管必须单对象授权、短期取回能力与到期清理，不能开放整个私有bucket。异步必须URL取件但没有安全上传途径时，该分支等待授权；其他本地/同步输入继续。费用涵盖轨道、输入与输出及重试实际usage，缺账单为unknown。

## 3. WorkBuddy是可选且有审核的连接器

依据官方英文Open Platform资料，需第三方应用注册/审核/启用与用户OAuth；不是把腾讯云通用key填上就能控制电脑。本次可访问范围主要是搜索索引的英文文档，未实测账号。应用类别与开放权限由平台批准结果决定。

候选流程：用户浏览器走官方授权 → server用code换凭据 → 查询本人local assistant状态 → 经Core批准后发任务 → 取状态/历史/artifacts → 对账。配置`client_id, client_secret, redirect_uri, explicit_scopes, token_store_ref`，强制state与redirect绑定；平台支持的PKCE等按当前正式契约执行，不臆造参数。

先申请/使用最小read scope：`user.localassistant.readable`；需要任务才增`user.localassistant.invokable`。云端task权限独立，不自动申请全部scope。`POST /openapi/v2/localassistant/message`可能触发工具执行；返回message_id只代表接收。官方文档标本地permission_response不能代答，保留人工批准。token有效期以响应expires_in为准，不把文档中互不一致的固定天数写死。

提交结果不明、不支持查询/幂等、设备离线、审核未通过均精确报告。发送后不通过再发相同自然语言“试一次”恢复。第一版不做全盘无人值守，不代理MFA，不把WorkBuddy视为模型API替代品。

## 4. 授权何时进行

| 门 | 最早时点/前置 | 用户操作与最小范围 | 缺失时继续什么 |
|---|---|---|---|
| AUTH-0 工程模型 | F0派工前 | 在本人CLI/应用完成Opus/Sol/Luna需要的正常登录；确认实际模型/effort/工程预算 | 可先文档/fake；某角色不可用如实降并发，不伪造调度 |
| AUTH-1 Moodle | G1本地probe和会话隔离测试就绪后，第一波内 | 本人正常Okta/MFA，已存在有效会话则最小只读验证；限定课程/环境 | G2/G3 parser、GC/GD、所有fake照常推进 |
| AUTH-2 百炼 | M2/M3协议fake通过前后，不等最终RC | 用户选择region/workspace/数据部署范围、允许模型、key、明确试验预算；先公开synthetic材料，再单独允许私人材料类别 | 解析/adapter/fake可完成；真人媒体与费用门BLOCKED |
| AUTH-3 搜索 | S1直连接线ready时 | 先复用已有获准路线；新增Exa/Perplexity key/额度才申请，逐provider补 | 可保留OR baseline；S2离线证据与目录继续 |
| AUTH-4 WorkBuddy | F0即准备应用资料；审核通过且callback/fake就绪才用户授权 | 正常应用申请；先read scope，后invokable及测试目录/动作；secret只到host | W0 fake完成，其他release不等待WorkBuddy |
| AUTH-5 记忆/交付 | R2隔离验证、D2卡片ready后 | 明确共享哪些scope与是否迁移旧记忆；测试Lark房间、真实文件外发另行许可 | 不开启旧记忆自动迁移；可本地ZIP验收 |
| AUTH-6 部署 | RC各必需门通过后 | 用户核准精确主机、commit、profile、env、迁移、备份、回滚、外发范围 | 保留CODE/LIVE_READ等已有状态，不标DEPLOYED |

这些是不同权限，不要求用户一次交全部key。控制台账户所有者自行填写密钥，不能发到聊天、Git、issue或模型trace。read key也可能产生费用，取得key不等于取得无限支出授权。付费预算未给时金额为未授权，不设置默认“随便烧”。

## 5. 身份、调用与预算检查顺序

可信owner/task绑定 → 数据范围允许 → provider/region允许 → 凭据在对应服务可读 → 预算预留 → API → 保存attempt与结果/usage → 原件回读/工具回执 → 交付。

允许读取Moodle不等于允许将文件发百炼；允许WorkBuddy read不等于允许它执行；用户说“用强模型”不等于允许换账号/地区。转发到其他provider须在允许集合且有相同数据授权，不能以fallback绕过去。

管理员界面/部署样例只暴露配置是否齐全、scope、预算与过期状态，不回传密钥正文。工程监工只看脱敏状态与计费量，不看用户资料。认证失效要明确请用户操作，不反复触发MFA。
