# 秘秘原生服务与交互渠道 · 统一注册表
整理日期：2026-11-28。历史调查输入，非运行注册表、安装配置或生产许可。所有候选尚未实测。后续产品边界（支付准入、用户自有云电脑、Mac 优先、渠道分离）以 [NEXT_STAGE](NEXT_STAGE.md) 为准；各项来源和权限必须重新核对。
## 产品定位
开源秘秘、自主部署；永恩收费的0级入口 API；用户自有常在线工作环境（自有 Mac / 服务器或用户直接向云厂商购买）；永恩初期仅可选云厂商推广返佣，不自行租赁服务器。原生接入 MCP 或官方 API/SDK/CLI 封装；社区 MCP 标明非官方，GUI 不作默认接入。
## 统计
原233项记录全部保留，补充44项候选，共277个名称记录。以下不是互不重叠的厂商数或已集成数。
| 角色 | 数量 |
|---|---:|
| native_service | 257 |
| model_backend | 1 |
| reference_adapter | 1 |
| private_social_excluded | 3 |
| financial_public_info_deferred | 3 |
| channel_only | 2 |
| financial_excluded | 10 |

## 渠道注册表
| 名称 | 角色 | 状态 |
|---|---|---|
| 微信 | channel_only | candidate_not_integrated |
| QQ | channel_only | candidate_not_integrated |
| Telegram | channel_only | candidate_not_integrated |
| WhatsApp | channel_only | candidate_not_integrated |
| LINE | channel_only | candidate_not_integrated |
| Discord | channel_only | candidate_not_integrated |
| 秘秘 Web / App | native_channel | existing_product_surface_not_retested |
| API 调用方自有界面 | api_consumer_channel | target_architecture |
| 企业微信 | optional_org_channel_and_service | candidate_not_integrated |
| 飞书/Lark | optional_org_channel_and_service | candidate_not_integrated |
| 钉钉 | optional_org_channel_and_service | candidate_not_integrated |
| Slack | optional_org_channel_and_service | candidate_not_integrated |
| Microsoft Teams | optional_org_channel_and_service | candidate_not_integrated |
| Google Chat | optional_org_channel_and_service | candidate_not_integrated |

## A 类 · 官方 MCP 文档或官方关联实现候选，独立准入和实际能力仍需验（42项）
| 服务 | 业务 | 授权 | 依据/范围 |
|---|---|---|---|
| [1688](https://github.com/next-1688/1688-utp-shopping) | 购物 | 搜索等无需买家身份，支付时绑定；依 host 要求 | 官方关联开源购物实现，采用 UTP MCP/CLI；Apache 2.0。搜索、购物车、订单；实际商业体由用户选择，支付身份绑定。上游 UTP 运行时及 host 条款另核。 |
| [Asana](https://developers.asana.com/docs/using-asanas-mcp-server) | 办公 | OAuth 及工作区管理员权限 | V2 MCP；注册 MCP OAuth 应用，工作区可阻止应用。 |
| [Atlassian Rovo](https://github.com/atlassian/atlassian-mcp-server) | 办公 | OAuth 2.1或API Token | Jira、Confluence等 |
| [Calendly](https://developer.calendly.com/docs/mcp/calendly-mcp-server) | 日程 | OAuth 2.1 + PKCE + DCR | 支持任何符合其 MCP/OAuth 要求的客户端，动态注册，无静态凭证方式。 |
| [ClickUp](https://developer.clickup.com/docs/connect-an-ai-assistant-to-clickups-mcp-server) | 办公 | OAuth 2.1 + PKCE；不接受个人 API Token | 自建客户端明确支持；按工作区及客户端限流。 |
| [GitHub](https://github.com/github/github-mcp-server) | 开发 | OAuth App或PAT | 仓库、代码、Issue、PR、Actions |
| [Gmail](https://developers.google.com/workspace/guides/configure-mcp-servers) | 办公与个人事务 | OAuth；应用验证和组织权限视范围而定 | Google Workspace 官方文档要求 Google Cloud 项目、OAuth 客户端、回调地址、AI agent 选项及数据政策；具体服务 scope 和当前工具范围另验。 |
| [Google Calendar](https://developers.google.com/workspace/guides/configure-mcp-servers) | 办公与个人事务 | OAuth；应用验证和组织权限视范围而定 | Google Workspace 官方文档要求 Google Cloud 项目、OAuth 客户端、回调地址、AI agent 选项及数据政策；具体服务 scope 和当前工具范围另验。 |
| [Google Chat](https://developers.google.com/workspace/guides/configure-mcp-servers) | 办公与个人事务 | OAuth；应用验证和组织权限视范围而定 | Google Workspace 官方文档要求 Google Cloud 项目、OAuth 客户端、回调地址、AI agent 选项及数据政策；具体服务 scope 和当前工具范围另验。 |
| [Google Docs](https://developers.google.com/workspace/guides/configure-mcp-servers) | 办公与个人事务 | OAuth；应用验证和组织权限视范围而定 | Google Workspace 官方文档要求 Google Cloud 项目、OAuth 客户端、回调地址、AI agent 选项及数据政策；具体服务 scope 和当前工具范围另验。 |
| [Google Drive](https://developers.google.com/workspace/guides/configure-mcp-servers) | 办公与个人事务 | OAuth；应用验证和组织权限视范围而定 | Google Workspace 官方文档要求 Google Cloud 项目、OAuth 客户端、回调地址、AI agent 选项及数据政策；具体服务 scope 和当前工具范围另验。 |
| [Google Maps](https://developers.google.com/maps/ai/maps-experience-agent-tools) | 地图 | Key或OAuth | 地点、路线、天气、空气质量 |
| [Google People API](https://developers.google.com/workspace/guides/configure-mcp-servers) | 办公与个人事务 | OAuth；应用验证和组织权限视范围而定 | Google Workspace 官方文档要求 Google Cloud 项目、OAuth 客户端、回调地址、AI agent 选项及数据政策；具体服务 scope 和当前工具范围另验。 |
| [Google Sheets](https://developers.google.com/workspace/guides/configure-mcp-servers) | 办公与个人事务 | OAuth；应用验证和组织权限视范围而定 | Google Workspace 官方文档要求 Google Cloud 项目、OAuth 客户端、回调地址、AI agent 选项及数据政策；具体服务 scope 和当前工具范围另验。 |
| [Google Slides](https://developers.google.com/workspace/guides/configure-mcp-servers) | 办公与个人事务 | OAuth；应用验证和组织权限视范围而定 | Google Workspace 官方文档要求 Google Cloud 项目、OAuth 客户端、回调地址、AI agent 选项及数据政策；具体服务 scope 和当前工具范围另验。 |
| [Google Tasks](https://developers.google.com/workspace/guides/configure-mcp-servers) | 办公与个人事务 | OAuth；应用验证和组织权限视范围而定 | Google Workspace 官方文档要求 Google Cloud 项目、OAuth 客户端、回调地址、AI agent 选项及数据政策；具体服务 scope 和当前工具范围另验。 |
| [Home Assistant](https://www.home-assistant.io/integrations/mcp_server) | 智能家居 | 用户自部署及OAuth | 用户暴露设备和状态、可选管理工具 |
| [Notion](https://www.notion.com/help/notion-mcp) | 待核 | 用户/工作区授权 | 官方明确支持任意 MCP 客户端连接；组织可限制批准客户端。 |
| [Shopify Shop](https://shopify.dev/docs/agents/shop-mcp) | 购物 | 公开搜索免鉴权，涉及买家账号按官方授权 | 官方支持应用后端及 MCP 客户端；商品搜索无需账号及 API Key，购物/账号权限区分。 |
| [Todoist](https://github.com/doist/todoist-mcp) | 国际服务 | OAuth | 官方远程 MCP 与可复用工具库，管理个人任务。 |
| [Trello](https://github.com/atlassian/trello-mcp-server) | 国际服务 | OAuth 2.0 | 任意兼容 MCP 客户端；单工作区连接，读写搜索授权。 |
| [WPS](https://open.wps.cn/documents/app-integration-dev/mcp-server/introduction) | 办公 | 企业试用申请 | WPS 365企业API；不能推及消费版所有能力 |
| [Zoom](https://developers.zoom.us/docs/mcp/servers/) | 待核 | OAuth 2.1 PKCE；需要相应开发/管理权限 | 支持自建外部 MCP client；会议、聊天等按产品开放。 |
| [企查查](https://agent.qcc.com/guide) | 企业信息 | API Key | 工商、法律、招投标、文档 |
| [博查搜索](https://github.com/BochaAI/bocha-search-mcp) | 搜索 | API Key | 全网搜索 |
| [同程商旅](https://tmc.ly.com/zh/resources/updates/open-mcp-skills-cli) | 出行 | 企业客户或合作伙伴 | 企业差旅资源及规则 |
| [彩云天气](https://docs.caiyunapp.com/weather-api/mcp.html) | 天气 | 开发者 API Key | 实时天气、小时及周预报、历史天气与预警；官方远程 HTTP 和本地 STDIO。 |
| [滴滴](https://mcp.didichuxing.com/) | 出行 | MCP Key，按等级开通 | Beta跳转；Pro呼叫、取消、联系司机；Pro+企业定制 |
| [百度地图](https://github.com/baidu-maps/mcp) | 地图 | AK及接口权限 | 位置、路线、天气 |
| [百度网盘](https://github.com/baidu-netdisk/mcp) | 文件 | 用户 Access Token | 官方支持 SSE 和本地 Python STDIO；上传工具仅本地接入。 |
| [知乎](https://developer.zhihu.com/docs?key=unified_mcp) | 社区搜索 | Access Secret / Bearer | 官方统一 MCP：站内搜索、全网搜索、热榜、直答；工具权限、配额分别核定。 |
| [腾讯乐享](https://github.com/tencent-lexiang/lexiang-mcp-server) | 办公 | OAuth 或 Access Token；组织权限 | 官方知识库 MCP，检索、阅读、创建编辑、结构管理、文件及会议录制导入。 |
| [腾讯会议](https://cloud.tencent.com/document/product/1095/133826) | 办公 | Token及账号权限 | 预约、日程、录制、纪要 |
| [腾讯地图](https://lbs.qq.com/service/MCPServer/MCPServerGuide/overview) | 地图 | Key及配额 | 地点、路线、交通、天气 |
| [腾讯文档](https://docs.qq.com/open/document/mcp/) | 办公 | QQ/微信账号授权 | 授权文档操作 |
| [语雀](https://github.com/yuque/yuque-mcp-server) | 知识管理 | 个人Token/会员资格待核 | 授权知识库操作 |
| [途牛](https://open.tuniu.com/mcp/docs/guide/mcp-auth.html) | 出行 | OAuth 2.1；CLI 可用开发者 API Key | 明确面向 AI Agent；支持 DCR、CIMD、预注册。远程 MCP 涵盖订单、酒店、国内机票、火车票、门票；CLI 另有其他旅行产品能力。 |
| [阿里云 PDS](https://help.aliyun.com/zh/pds/drive-and-photo-service-ent/getting-started/connect-and-use-pds-mcp-services) | 网盘 | PDS服务授权 | 企业云盘文件和知识库；非普通阿里云盘 |
| [飞书/Lark](https://github.com/larksuite/lark-openapi-mcp) | 办公 | App ID/Secret；用户 OAuth；按需最小 scope | 官方 MCP，Beta；应用及用户身份按 scope 调用。README 明示文件上传下载、直接编辑云文档暂不支持。飞书和 Lark 应用凭证独立。 |
| [飞常准](https://ai.variflight.com/zh) | 出行 | API Key或OAuth | 航班动态、价格、铁路时刻与余票 |
| [高德地图](https://developer.amap.com/pages/terms/) | 地图 | 开发者 Key，商业许可按实际使用场景 | 本轮重核平台条款：商业许可及封装限制。此前官方 MCP 文档为历史证据，不能推断商业 API 聚合转售已获许可。 |
| [麦当劳中国](https://open.mcd.cn/mcp) | 餐饮 | 个人扫码激活Token | 到店、外送、订单、优惠、营养 |

## B 类 · 官方入口或 MCP 线索，限制、证据或准入待核（25项）
| 服务 | 业务 | 授权 | 依据/范围 |
|---|---|---|---|
| [Booking.com](https://developers.booking.com/mcp-server/docs/get-started) | 出行 | Affiliate ID + Demand API Key | 官方 MCP 面向 Demand API 合作伙伴，明确需要 partner onboarding。 |
| [Dropbox](https://help.dropbox.com/integrations/connect-dropbox-mcp-server) | 待核 | OAuth | 官方公开 beta；DCR 信任客户端列表，独立客户端支持需要核实/申请。 |
| [Figma](https://developers.figma.com/docs/figma-mcp-server/remote-server-installation/) | 设计 | Figma OAuth；客户端准入 | 官方 MCP 仅允许目录内客户端；新客户端需候补申请。REST API 另行评估，不能等同 MCP 能力。 |
| [flomo](https://help.flomoapp.com/advance/mcp) | 知识管理 | 会员/授权待核 | 笔记检索等，具体工具待核 |
| [Google Classroom](https://developers.google.com/workspace/guides/configure-mcp-servers/) | 待核 | OAuth及预览资格 | 官方 MCP Developer Preview |
| [Google Workspace Universal Search](https://developers.google.com/workspace/guides/configure-mcp-servers/) | 待核 | OAuth及预览资格 | 官方 MCP Developer Preview |
| [Microsoft Work IQ](https://learn.microsoft.com/microsoft-365/admin/manage/apps/governance) | 办公 | Entra ID及管理员权限 | Teams、Outlook、Word、OneDrive、SharePoint等；预览/租户治理条件 |
| [Slack](https://slack.com/help/articles/48855576908307-Guide-to-the-Slack-MCP-server) | 办公 | 应用及工作区授权 | Slack MCP已发布，独立客户端准入与权限需查 |
| [中国电信](https://mcpcoverage.com/) | 通信 | 合作方appId | 天翼账号身份授权；不等于话费套餐操作 |
| [天猫](https://developer.alibaba.com/docs/doc.htm?articleId=104559&docType=1&treeId=458) | 购物 | 开发者权限 | 共享淘宝开放平台线索，消费端权限需单验 |
| [得到大脑](https://doc.biji.com/) | 知识管理 | 待核 | 此前会员 MCP 线索 |
| [微博](https://open.weibo.com/cli/manual/mcp) | 待核 | 待核 | 找到官方文档入口，正文不可读。 |
| [快递100](https://api.kuaidi100.com/) | 物流 | Key或公开额度待核 | 物流查询及运费估算 |
| [抖音](https://partner.open-douyin.com/docs/resource/zh-CN/dop/ability/mcp-service/mcp-service-desc) | 社区搜索 | client_token / access_token | 官方服务广场支持自建客户端；具体搜索工具按审核开通。 |
| [淘宝](https://developer.alibaba.com/docs/doc.htm?articleId=122221&docType=1&treeId=843) | 购物 | 开发者权限 | 开放平台有MCP收费及审批；消费端桌面版据二手监测暂停；不等于买家订单接口 |
| [瑞幸咖啡](https://open.lkcoffee.com/docs) | 餐饮 | 用户Token | 到店自取下单线索，官方文档未能读取正文 |
| [生财有术](https://scys.com/) | 知识管理 | 待核 | 此前会员 MCP 线索 |
| [美团](https://developer.meituan.com/ai-hub/mcp-list) | 本地生活 | 商家或合作方权限 | 商家侧MCP；跑腿官方接入线索；普通外卖下单未确认 |
| [美图秀秀](https://www.miraclevision.com/) | 设计 | 待核 | 此前官方 MCP 线索 |
| [腾讯微云](https://www.weiyun.com/act/openclaw) | 网盘 | 个人 MCP Token | 腾讯自托管 Agent 注册表明确列为官方远程 MCP，文件列表、传输与管理；微云自身文档及独立准入待验。 |
| [转转](https://open.zhuanzhuan.com/) | 购物 | 个人Token | 二手商品搜索、只读 |
| [钉钉](https://open.dingtalk.com/document/ai-dev/dingtalk-server-api-mcp-overview) | 办公 | 开放平台应用权限待核 | 找到官方 MCP 文档入口，正文不可读。 |
| [问卷星](https://github.com/wjxcom/wjx-ai-kit) | 办公 | 待核 | 此前 MCP 线索 |
| [问卷网](https://mcp.wenjuan.com) | 办公 | 待核 | 此前 MCP 线索 |
| [顺丰同城](https://www.sf-intra-city.com/) | 物流 | 待核 | 此前官方 MCP 线索；接口未重新核验 |

## C 类 · 正式 API/SDK/CLI 封装候选；部分仅有来源线索（23项）
| 服务 | 业务 | 授权 | 依据/范围 |
|---|---|---|---|
| [QQ邮箱](https://github.com/zackchewa/awesome-china-mcp) | 通讯 | 邮箱授权码 | IMAP/SMTP授权邮件读写 |
| [QQ音乐](https://y.qq.com/n/ryqq_v2/qqmusic_skills) | 待核 | 个人 API Key | 腾讯连接器注册表列出搜歌、排行榜、歌单与听歌报告；播放控制未证实。 |
| [V2EX](https://v2ex.com/help/api) | 待核 | Personal Access Token | 官方 REST API 2.0 Beta 支持节点、主题、回复等。 |
| [京东](https://union.jd.com/) | 购物 | 联盟AppKey | 联盟商品检索、优惠与转链；关键词搜索需申请 |
| [企业微信](https://github.com/WecomTeam/wecom-cli) | 办公 | 企业微信账号扫码，机器人凭证可选；按组织权限 | 官方 MIT CLI；邮件、文档、表格、待办、日程、会议、微盘、通讯录及机器人消息；官方插件可参考，通用 MCP 未确认。封装不依赖用户安装 Skill。 |
| [元典法律](https://open.chineselaw.com/profile) | 法律信息 | API Key | 腾讯连接器注册表列出法规、案例等；上游授权待验。 |
| [公众号助手](https://cloud.tencent.cn/document/product/1301/100187) | 待核 | 待核 | 官方公众号 API 存在；仅已授权公众号运营能力，不代表个人微信消息或全站内容搜索。 |
| [夸克网盘](https://www.quark.cn/documents/help/quark-drive-skill) | 网盘 | OAuth及部分会员 | 文件搜索读写、分享 |
| [微信读书](https://weread.qq.com/r/weread-skills) | 待核 | 个人 API Key | 腾讯连接器注册表列出书架、读书笔记；原始接口合同待验。 |
| [拼多多](https://jinbao.pinduoduo.com/) | 购物 | 推手及应用凭证 | 多多进宝检索、推广链接 |
| [携程问道](https://qclaw.qq.com/docs/208231741261246464.html) | 出行 | 个人 Token | 腾讯连接器注册表列出旅行问答推荐；不等于购票。 |
| [网易云音乐](https://music.163.com/st/ncmcli) | 音乐 | 开放平台及用户授权 | 官方CLI搜索、歌单、播放控制线索 |
| [美团旅游](https://developer.meituan.com/hotel-travel-skill) | 出行 | 个人开发者 Token | 腾讯连接器注册表列出机酒火车票、景点及行程问答；不等于外卖下单。 |
| [腾讯 IMA](https://ima.qq.com/agent-interface) | 知识管理 | API Key + Client ID | 腾讯连接器注册表列出笔记和知识库搜索、读写；上游合同待验。 |
| [腾讯新闻](https://news.qq.com/exchange?scene=appkey) | 社区搜索 | 个人 API Key | 腾讯连接器注册表列出新闻搜索、热点；上游合同待验。 |
| [萤石云视频](https://open.ys7.com/cn/s/supportcenter) | 待核 | 待核 | 集团级官方 API/SDK 已确认；本应用具体功能和账号权限待核。 |
| [萤石云视频HD](https://open.ys7.com/cn/s/supportcenter) | 待核 | 待核 | 集团级官方 API/SDK 已确认；本应用具体功能和账号权限待核。 |
| [萤石商业智居](https://open.ys7.com/cn/s/supportcenter) | 待核 | 待核 | 集团级官方 API/SDK 已确认；本应用具体功能和账号权限待核。 |
| [萤石大师](https://open.ys7.com/cn/s/supportcenter) | 待核 | 待核 | 集团级官方 API/SDK 已确认；本应用具体功能和账号权限待核。 |
| [萤石工作室](https://open.ys7.com/cn/s/supportcenter) | 待核 | 待核 | 集团级官方 API/SDK 已确认；本应用具体功能和账号权限待核。 |
| [萤石智家](https://open.ys7.com/cn/s/supportcenter) | 待核 | 待核 | 集团级官方 API/SDK 已确认；本应用具体功能和账号权限待核。 |
| [萤石派](https://open.ys7.com/cn/s/supportcenter) | 待核 | 待核 | 集团级官方 API/SDK 已确认；本应用具体功能和账号权限待核。 |
| [飞猪](https://flyai.open.fliggy.com/) | 出行 | API Key | 腾讯连接器注册表列出旅游搜索官方平台；外部 MCP 合同未核。 |

## D 类 · 第三方 MCP；需核上游、授权及运行方式（5项）
| 服务 | 业务 | 授权 | 依据/范围 |
|---|---|---|---|
| [12306](https://github.com/Joooook/12306-mcp) | 出行 | 接口实际限制待验 | 第三方车票、车站及中转查询，不代表官方购票能力。 |
| [B站](https://github.com/huccihuang/bilibili-mcp-server) | 社区搜索 | 具体上游认证待核 | 第三方项目声明搜索视频、用户、直播、专栏和弹幕。 |
| [小红书](https://openaccount.xiaohongshu.com/docs/scope) | 社区 | 官方 OAuth 仅基础资料；第三方各自鉴权 | 官方外部 OAuth 当前仅 basic_info；用户笔记读写及详细档案仍在规划。全站检索未证实；非官方候选不得默认启用浏览器或未授权数据源。 |
| [快手](https://qovia.ai/zh/docs/mcp) | 待核 | 第三方供应商凭证 | 第三方数据服务列出快手 MCP；未核实具体能力和上游授权。 |
| [闲鱼](https://github.com/Subwoofer91/xianyu-mcp) | 待核 | 用户登录 | 第三方只读浏览器 MCP，依赖本地 Chrome 登录态，不支持下单。 |

## E 类 · 待调查或合作，不代表无接口（162项）
| 服务 | 业务 | 授权 | 依据/范围 |
|---|---|---|---|
| AcFun | 待核 | 待核 | 待核 |
| Adobe Workfront | 办公 | 待核 | 此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验 |
| [AllTrails](https://github.com/VoltAgent/official-mcp-servers) | 国际服务 | 独立客户端支持、账户授权及合作限制待核 | 徒步路线；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。 |
| [Audible](https://github.com/VoltAgent/official-mcp-servers) | 国际服务 | 独立客户端支持、账户授权及合作限制待核 | 有声书推荐；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。 |
| AWS | 开发 | 待核 | 此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验 |
| Azure | 开发 | 待核 | 此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验 |
| BOSS直聘 | 待核 | 待核 | 待核 |
| [Box](https://github.com/VoltAgent/official-mcp-servers) | 国际服务 | 独立客户端支持、账户授权及合作限制待核 | 文件；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。 |
| [Cal.com](https://github.com/VoltAgent/official-mcp-servers) | 国际服务 | 独立客户端支持、账户授权及合作限制待核 | 日程预约；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。 |
| [Canva](https://github.com/VoltAgent/official-mcp-servers) | 国际服务 | 独立客户端支持、账户授权及合作限制待核 | 设计；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。 |
| Cloudflare | 开发 | 待核 | 此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验 |
| Craft | 知识管理 | 待核 | 此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验 |
| [Docusign](https://github.com/VoltAgent/official-mcp-servers) | 国际服务 | 独立客户端支持、账户授权及合作限制待核 | 电子签名；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。 |
| ElevenLabs | 创作 | 待核 | 此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验 |
| Evernote | 知识管理 | 待核 | 此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验 |
| [Expedia](https://github.com/VoltAgent/official-mcp-servers) | 国际服务 | 独立客户端支持、账户授权及合作限制待核 | 旅行推荐；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。 |
| Firebase | 开发 | 待核 | 此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验 |
| Fresha | 本地生活 | 待核 | 此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验 |
| [Gamma](https://github.com/VoltAgent/official-mcp-servers) | 国际服务 | 独立客户端支持、账户授权及合作限制待核 | 演示文稿；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。 |
| GitLab | 开发 | 待核 | 此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验 |
| Glovo | 餐饮 | 待核 | 此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验 |
| Grafana | 开发 | 待核 | 此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验 |
| [Granola](https://github.com/VoltAgent/official-mcp-servers) | 国际服务 | 独立客户端支持、账户授权及合作限制待核 | 会议笔记；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。 |
| Hugging Face | 研究 | 待核 | 此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验 |
| IFTTT | 自动化 | 待核 | 此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验 |
| [Instacart](https://github.com/VoltAgent/official-mcp-servers) | 国际服务 | 独立客户端支持、账户授权及合作限制待核 | 食品采购；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。 |
| Kaggle | 研究 | 待核 | 此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验 |
| Kakao Map | 地图 | 待核 | 此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验 |
| Kimi | 待核 | 待核 | 待核 |
| Kwai | 待核 | 待核 | 待核 |
| Linear | 办公 | 待核 | 此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验 |
| [Lucid](https://github.com/VoltAgent/official-mcp-servers) | 国际服务 | 独立客户端支持、账户授权及合作限制待核 | 图表；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。 |
| monday.com | 办公 | 待核 | 此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验 |
| MongoDB | 开发 | 待核 | 此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验 |
| NAVER | 搜索及购物 | 待核 | 此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验 |
| Neon | 开发 | 待核 | 此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验 |
| Netlify | 开发 | 待核 | 此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验 |
| O’Reilly | 学习 | 待核 | 此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验 |
| PostHog | 开发 | 待核 | 此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验 |
| QQ农场 | 待核 | 待核 | 待核 |
| QQ同步助手 | 待核 | 待核 | 待核 |
| QQ浏览器 | 待核 | 待核 | 待核 |
| QQ游戏 | 待核 | 待核 | 待核 |
| QQ输入法 | 待核 | 待核 | 待核 |
| QQ阅读 | 待核 | 待核 | 待核 |
| QQ音乐HD | 待核 | 待核 | 待核 |
| QQ飞车 | 待核 | 待核 | 待核 |
| Railway | 开发 | 待核 | 此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验 |
| [Readwise](https://github.com/VoltAgent/official-mcp-servers) | 国际服务 | 独立客户端支持、账户授权及合作限制待核 | 阅读笔记；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。 |
| Reddit | 公共社区 | 待核 | 此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验 |
| Redis | 开发 | 待核 | 此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验 |
| Sentry | 开发 | 待核 | 此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验 |
| SignNow | 办公 | 待核 | 此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验 |
| [SketchUp](https://github.com/VoltAgent/official-mcp-servers) | 国际服务 | 独立客户端支持、账户授权及合作限制待核 | 三维建模；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。 |
| SnackVideo | 待核 | 待核 | 待核 |
| [Spotify](https://github.com/VoltAgent/official-mcp-servers) | 国际服务 | 独立客户端支持、账户授权及合作限制待核 | 音乐与播客；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。 |
| [Strava](https://github.com/VoltAgent/official-mcp-servers) | 国际服务 | 独立客户端支持、账户授权及合作限制待核 | 运动记录；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。 |
| [StubHub](https://github.com/VoltAgent/official-mcp-servers) | 国际服务 | 独立客户端支持、账户授权及合作限制待核 | 演出票务；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。 |
| Supabase | 开发 | 待核 | 此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验 |
| TapTap | 待核 | 待核 | 待核 |
| Ticketmaster | 娱乐 | 待核 | 此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验 |
| [Tripadvisor](https://github.com/VoltAgent/official-mcp-servers) | 国际服务 | 独立客户端支持、账户授权及合作限制待核 | 酒店评论及景点；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。 |
| [Trivago](https://github.com/VoltAgent/official-mcp-servers) | 国际服务 | 独立客户端支持、账户授权及合作限制待核 | 住宿比价；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。 |
| [Uber](https://github.com/VoltAgent/official-mcp-servers) | 国际服务 | 独立客户端支持、账户授权及合作限制待核 | 叫车估价；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。 |
| [Uber Eats](https://github.com/VoltAgent/official-mcp-servers) | 国际服务 | 独立客户端支持、账户授权及合作限制待核 | 餐厅与外卖；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。 |
| UC浏览器 | 待核 | 待核 | 待核 |
| Udemy Business | 学习 | 待核 | 此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验 |
| Vercel | 开发 | 待核 | 此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验 |
| [Viator](https://github.com/VoltAgent/official-mcp-servers) | 国际服务 | 独立客户端支持、账户授权及合作限制待核 | 当地活动；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。 |
| [Whimsical](https://github.com/VoltAgent/official-mcp-servers) | 国际服务 | 独立客户端支持、账户授权及合作限制待核 | 流程图；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。 |
| WorkBuddy | 待核 | 待核 | 待核 |
| Wrike | 办公 | 待核 | 此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验 |
| X | 公共社区 | 待核 | 此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验 |
| YouTube | 媒体 | 待核 | 此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验 |
| Zapier | 自动化 | 待核 | 此前讨论中的目录/平台候选；官方 MCP、独立准入及能力需核验 |
| [Zomato](https://github.com/VoltAgent/official-mcp-servers) | 国际服务 | 独立客户端支持、账户授权及合作限制待核 | 餐饮；目录列出厂商MCP，部分仅限指定客户端；未确认Mimi准入。 |
| 一甜相机 | 待核 | 待核 | 待核 |
| 中国移动 | 待核 | 待核 | 待核 |
| 中国联通 | 待核 | 待核 | 待核 |
| 书旗小说 | 待核 | 待核 | 待核 |
| 优酷 | 待核 | 待核 | 待核 |
| 元宝 | 待核 | 待核 | 待核 |
| 全民K歌 | 待核 | 待核 | 待核 |
| 千问 | 待核 | 待核 | 待核 |
| 千问AI穿戴 | 待核 | 待核 | 待核 |
| 去哪儿 | 待核 | 待核 | 待核 |
| 口碑 | 待核 | 待核 | 待核 |
| 可灵AI | 待核 | 待核 | 待核 |
| 和平精英 | 待核 | 待核 | 待核 |
| 和平营地 | 待核 | 待核 | 待核 |
| 哈啰 | 待核 | 待核 | 待核 |
| [唯品会](https://mcpcoverage.com/) | 购物 | 扫码 | 商品搜索、详情及促销；无下单实证 |
| 喜番 | 待核 | 待核 | 待核 |
| 回森 | 待核 | 待核 | 待核 |
| 地下城与勇士：起源 | 待核 | 待核 | 待核 |
| 大众点评 | 待核 | 待核 | 待核 |
| 大麦 | 待核 | 待核 | 待核 |
| 夸克 | 待核 | 待核 | 待核 |
| 应用宝 | 待核 | 待核 | 待核 |
| 微信小店助手 | 待核 | 待核 | 待核 |
| 微信输入法 | 待核 | 待核 | 待核 |
| 心悦俱乐部 | 待核 | 待核 | 待核 |
| 快影 | 待核 | 待核 | 待核 |
| 快手免费小说 | 待核 | 待核 | 待核 |
| 快手极速版 | 待核 | 待核 | 待核 |
| 快手直播伴侣 | 待核 | 待核 | 待核 |
| 快手轻量版 | 待核 | 待核 | 待核 |
| 快看点 | 待核 | 待核 | 待核 |
| 懒人听书 | 待核 | 待核 | 待核 |
| 懒人听书大字版 | 待核 | 待核 | 待核 |
| 掌上英雄联盟 | 待核 | 待核 | 待核 |
| 搜狗浏览器极速版 | 待核 | 待核 | 待核 |
| 搜狗输入法 | 待核 | 待核 | 待核 |
| [携程](https://mcpcoverage.com/) | 出行 | 个人授权码 | 问道授权码；机票铁路查询线索，预订未证实 |
| 欢乐斗地主 | 待核 | 待核 | 待核 |
| 滴滴企业版 | 待核 | 待核 | 待核 |
| 火影忍者 | 待核 | 待核 | 待核 |
| 点淘 | 待核 | 待核 | 待核 |
| 猫眼 | 待核 | 待核 | 待核 |
| 王者荣耀 | 待核 | 待核 | 待核 |
| 王者荣耀世界 | 待核 | 待核 | 待核 |
| 王者营地 | 待核 | 待核 | 待核 |
| 盒马 | 待核 | 待核 | 待核 |
| 穿越火线-枪战王者 | 待核 | 待核 | 待核 |
| 米家 | 待核 | 待核 | 待核 |
| 美团众包 | 待核 | 待核 | 待核 |
| 美团优选 | 待核 | 待核 | 待核 |
| 美团外卖 | 待核 | 待核 | 待核 |
| 美团打车 | 待核 | 待核 | 待核 |
| 美团接单宝 | 待核 | 待核 | 待核 |
| 美团民宿 | 待核 | 待核 | 待核 |
| 美团直播助手 | 待核 | 待核 | 待核 |
| 美团骑手 | 待核 | 待核 | 待核 |
| 脉脉 | 待核 | 待核 | 待核 |
| 腾讯云音视频 | 待核 | 待核 | 待核 |
| 腾讯体育 | 待核 | 待核 | 待核 |
| 腾讯先锋 | 待核 | 待核 | 待核 |
| 腾讯动漫 | 待核 | 待核 | 待核 |
| 腾讯医典 | 待核 | 待核 | 待核 |
| 腾讯微视 | 待核 | 待核 | 待核 |
| 腾讯手机管家 | 待核 | 待核 | 待核 |
| 腾讯手游加速器 | 待核 | 待核 | 待核 |
| 腾讯搜活帮 | 待核 | 待核 | 待核 |
| 腾讯日历 | 待核 | 待核 | 待核 |
| 腾讯相册管家 | 待核 | 待核 | 待核 |
| 腾讯翻译君 | 待核 | 待核 | 待核 |
| 腾讯视频 | 待核 | 待核 | 待核 |
| 航旅纵横 | 待核 | 待核 | 待核 |
| 英雄联盟手游 | 待核 | 待核 | 待核 |
| 菜鸟 | 待核 | 待核 | 待核 |
| 虎牙直播 | 待核 | 待核 | 待核 |
| 起点读书 | 待核 | 待核 | 待核 |
| 超级课程表 | 待核 | 待核 | 待核 |
| 逆战：未来 | 待核 | 待核 | 待核 |
| 酷我音乐 | 待核 | 待核 | 待核 |
| 酷狗概念版 | 待核 | 待核 | 待核 |
| 酷狗直播 | 待核 | 待核 | 待核 |
| 酷狗铃声 | 待核 | 待核 | 待核 |
| 酷狗音乐 | 待核 | 待核 | 待核 |
| 钓鱼人 | 待核 | 待核 | 待核 |
| 阿里云 | 待核 | 待核 | 待核 |
| 饿了么 | 待核 | 待核 | 待核 |

## 单独管理或排除的记录
| 名称 | 角色 |
|---|---|
| DeepSeek | 模型后端，独立注册 |
| DSH 三平台购物适配器 | 参考实现，非独立服务 |
| QQ | 仅交互渠道 |
| QQ空间 | 不操控私人社交平台 |
| 中国工商银行 | 排除金融账户及交易 |
| 中国工商银行总行 | 排除金融账户及交易 |
| 工行深圳分行（融e生活） | 排除金融账户及交易 |
| 工银亚洲 | 排除金融账户及交易 |
| 微信 | 仅交互渠道 |
| 招商银行 | 排除金融账户及交易 |
| 指南针股票 | 仅公开资讯候选，暂缓 |
| 掌上生活 | 排除金融账户及交易 |
| 探探 | 不操控私人社交平台 |
| 支付宝 | 排除金融账户及交易 |
| 校园安心付 | 排除金融账户及交易 |
| 腾讯理财通 | 排除金融账户及交易 |
| 腾讯自选股 | 仅公开资讯候选，暂缓 |
| 重庆农商行 | 排除金融账户及交易 |
| 陌陌 | 不操控私人社交平台 |
| 雪球 | 仅公开资讯候选，暂缓 |

## 待核事项
- 云端 API 是只返回工具调用计划、执行用户隔离环境内的工具，还是也代理部分上游请求：具体合同未冻结。
- 公开金融资讯三项暂缓、禁止账户交易；私聊社交平台范围按本轮解释扩展至QQ空间、陌陌、探探。
- 同一生态下多个产品可共享适配器，但不能用一款应用的权限证明另一款可用。
- 没有实际申请 Key、OAuth 登录、initialize、tools/list 或 tools/call；所有记录均未验收。
- 本轮部分条目只复核腾讯开源连接器，不是上游 API 原始合同；其他历史证据和待核线索保留。
