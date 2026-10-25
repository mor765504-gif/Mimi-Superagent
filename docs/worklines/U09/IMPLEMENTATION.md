# U09 · 文件与图片附件施工指导

> 状态：指导已准备；功能代码尚未实现/未验收。本文件与 Draft PR 只交付施工依据。

- 功能 ID：`attachments`；分支：`feat/ui26-u09-attachments`；PR 目标：`main`，保持 Draft。
- 本线目录：`docs/worklines/U09/`；机读任务见 [task.json](task.json)。
- 范围：完成审阅版全部承诺行为；同线必要后端差量关联 `assisthub` companion PR。

## 1. 开工前必读

- [docs/CONSTRUCTION.md](../../CONSTRUCTION.md)：施工边界、共享写入、差量验证与停止条件。
- [docs/ARCHITECTURE.md](../../ARCHITECTURE.md)：前端窄拆分、既有后端和状态归属。
- [docs/ACCEPTANCE.md](../../ACCEPTANCE.md)：用户行为、证据分层和组合验收。
- [source-lock.json](../../../source-lock.json)：固定 UI、Core、Hermes 和分支候选来源；由 I0 更新。
- 本文引用的源码只读检查相关符号、直接调用者和既有测试；无需重新全仓调查。

## 2. 目标与完整承诺行为

复用附件 chip、选择/移除和引用；补浏览器上传至私有 staging、宿主登记 MaterialRef 与会话绑定。维护直接复用的链接收取/原件/预览接线。

- 保留文件/图片选择、附件 chip、预览、移除、引用和发送；真实上传失败时保留可重试状态，不只记录文件名。
- 上传字节进入私有 staging，由可信宿主收纳原件并取得 MaterialRef，再登记至现有材料读取/处理边界。
- 消息绑定附件引用到发送时锁定的 session，重载历史后原件仍可通过授权入口重新读取。
- 取消未发送附件清理对应临时上传/预览状态；已发送材料不被 UI 移除动作误删，不展示未发生的发送成功。
- 拒绝类型/大小、损坏或绑定不符、部分失败和来源不可用均显示真实原因；限额采用实际宿主配置。
- 直接复用链接收取、原件、签名预览、采纳/忽略回执与引用；原件成功不自动表示所有派生处理成功。
- 直接复用归属：链接收取、原件与预览（link intake、原件、签名预览与引用）

## 3. 固定源码与精确入口

下表是已审设计及缓存源码的固定引用；代码存在、候选 PR 存在、宿主已部署和验收通过分别记录。

| 来源文件（固定 SHA） | 符号与复用范围 | 来源限制 |
|---|---|---|
| [docs/ui/workshop-panel.html](https://github.com/mor765504-gif/research-agent-v2/blob/6f53951dc4fe13293dab06bc362a692050f548e8/docs/ui/workshop-panel.html) | `renderAttach / send / pick-file / pick-img / unattach / quote / quote-one`；保留现有布局、样式、丸子与交互入口；样例对象不是领域状态权威。 | UI 固定源 |
| [core/assisthub_core/service_host.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/core/assisthub_core/service_host.py) | `CoreServiceHost.call`；host-only materials/adopt_original 接 staged_name、declared_mime、original_name、source_ref；scope 由宿主配置 | main |
| [adapters/multimodal/production.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/adapters/multimodal/production.py) | `MaterialRegistry.register / row / lookup`；register 接收完整 MaterialRef 与字节，校验 sha256、owner/绑定后登记；不负责从文件名创造 ref | main |
| [adapters/multimodal/mcp_server.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/adapters/multimodal/mcp_server.py) | `tools_list / call_tool`；inspect_media / parse_document / inspect_visual | main |
| [deploy/hermes/plugins/school_ingress/__init__.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/deploy/hermes/plugins/school_ingress/__init__.py) | `_register_media`；wecom owner DM：media_urls → MaterialRef，支持 PDF/EPUB 附件 | main |
| [adapters/share_intake/mcp_server.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/adapters/share_intake/mcp_server.py) | `TOOL_SPECS`；link_intake_create(text) / share_intake_create / share_intake_apply / share_intake_dismiss | main |
| [adapters/share_intake/link_host.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/adapters/share_intake/link_host.py) | `LinkHost`；SecureFetcher → Core original adoption → snapshot / signed download | main |
| [adapters/share_intake/README.md](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/adapters/share_intake/README.md) | `link intake / material delivery`；12 类链接来源、原件与派生文本、retention、apply/dismiss 回执 | main |
| [adapters/capability_contracts/models.py](https://github.com/mor765504-gif/assisthub/blob/6c09ec925395ead87fd97c95198a6c34b3db872d/adapters/capability_contracts/models.py) | `MaterialRef / MaterialRef.validate`；source_ref/revision/sha256/mime/original_name/blob_ref/fetched_at/locators/kind 的既有严格契约 | Core 固定 main 来源 |

## 4. 写集与唯一所有者

| 允许本线写入 | 用途 |
|---|---|
| `web/features/attachments/` | 本线专属适配/动作/行为验证 |
| `server/features/attachments/` | 本线专属适配/动作/行为验证 |
| `tests/features/attachments/` | 本线专属适配/动作/行为验证 |
| `web/shared/materials/` | U09 唯一维护 web/shared/materials/（含 links.js）与 server/shared/materials.py。 |
| `server/shared/materials.py` | U09 唯一维护 web/shared/materials/（含 links.js）与 server/shared/materials.py。 |


- I0 独占 `index.html`、`web/shell/**`、`web/styles/**`、`web/shared/http.js`、`server/app.py`、`server/auth/**`、`server/shared/transport.py`、`contracts/common/**`、根依赖与 CI；本线提交挂载需求，由 I0 集成。
- C0 独占 `control/ui26` 的运行账本与公共控制文档；本线回报证据，不手改第二份总状态。
- U01 维护消息发送与会话身份，U10 消费音频 MaterialRef，U14/U20 消费材料查看/引用；本线不复制 ASR job、交付状态或消息引擎。
- `server/features/` 仅转发、绑定身份、转换字段和投影回执；Core/Hermes 继续拥有领域状态，不在 lab 另建领域数据库。
- 同线 companion PR 落点：`core/assisthub_core/service_host.py`；`adapters/multimodal/production.py`。拟新增/接点不是现有文件事实；共享注册、迁移编号由 I0 单一写入。

## 5. 消费与产出契约

下列契约在本线既有 feature 路径或本指导中固定；公共契约缺口提交其 owner，不主动新增公共 contracts 目录。既有字段按原名引用，新增投影不得冒充当前已有 HTTP 路由。

| 方向 | 最小契约 | owner / 消费者 |
|---|---|---|
| 消费/产出 | 上传入参为实际文件字节、声明 MIME/原名和可信来源上下文；staged_name 由宿主分配，不接受任意客户端文件路径。 | U09 服务适配；既有 staging |
| 消费/产出 | Core materials/adopt_original 收纳原件；MaterialRegistry.register(ref, content, category) 验证并登记完整 ref。 | 既有 Core/材料权威 |
| 产出 | 复用完整 MaterialRef：source_ref、revision、sha256、mime、original_name、blob_ref、fetched_at、locators、kind。 | U10/U14/U20；不造平行材料 ID |
| 产出 | 附件状态区分已选、上传中、已登记待发送、失败/取消和已绑定消息；每项保留自己的回执。 | 附件 chip / U01 发送桥 |
| 消费/产出 | 消息发送绑定 session 与 MaterialRef/来源引用；历史用真实消息身份回读，未知 POST 不自动重复发送。 | U01 |
| 消费/产出 | link intake snapshot_id/proposal_set_hash/MaterialRef、签名有效期、evidence refs 与 apply/dismiss 回执。 | 既有 Share Intake / LinkHost |
| 产出 | 授权原件读取/预览与明确的过期/拒绝；不把私有 blob 路径或宿主凭据暴露给浏览器。 | 材料查看消费者 |

## 6. 必须消除的设计歧义

- 浏览器 object URL 只是本地预览，Hermes artifacts 端点也不等于通用附件上传；必须证明真实字节进入现有材料权威且可重新读取。
- MaterialRegistry.register 消费已经存在的完整 ref 并校验字节；先由 Core 收纳产生权威引用，再登记处理边界，不能只用文件名伪造 ref。
- materials/adopt_original 是宿主操作，不是已存在的浏览器 URL。新增浏览器入口只在本线适配并由 I0 挂载，不让客户端传 scope 或任意路径。
- LinkHost 可能返回已投递卡片回执；浏览器绑定正确测试 ingress 并尊重回执，不能重复外发。复用已有来源/派生能力范围，不为预览新建抓取转换平台。

## 7. 可执行施工步骤

### 步骤 1：冻结附件和材料边界

对照 MaterialRef、adopt_original、MaterialRegistry 与原 renderAttach，确定上传/登记/发送/取消各阶段回执；给 U10 提供相同契约的音频临时文件 fixture。
产出检查：附件身份来自权威 ref，取消和部分失败含义明确，未把上传当发送。

### 步骤 2：实现私有上传与登记

本线薄服务接收字节到受控 staging，采用宿主大小/MIME规则和可信 source_ref；调用 Core 收纳及既有材料登记，必要缺口在同线 companion PR 补齐。
产出检查：实际原件字节与 ref 的 sha256/绑定一致，浏览器不能选择私有路径或 owner。

### 步骤 3：接完整附件 UI 与会话发送

保留选文件/图片、chip、引用和移除；object URL 仅作即时预览并在移除时释放。发送调用 U01 锁定原 session 并带已登记材料，状态按各阶段回执显示。
产出检查：切换会话、取消或单附件失败不会串引用、误删已发送原件或假报发送成功。

### 步骤 4：复用链接原件与预览

接 link_intake_create/share_intake 的现有流程，呈现 snapshot、签名下载/预览与 apply/dismiss；保留 proposal_set_hash、过期和已有投递回执。
产出检查：可追溯原件及来源；已投递卡片不重复发送，派生失败与原件成功分开。

### 步骤 5：验证真实字节并交付消费者

上传已知文件、图片和供 U10 使用的音频材料，发送后重载并授权读取原件；跑取消/拒绝/失败恢复，再与链接预览做一次组合检查。
产出检查：原件可核对，MaterialRef 消费者共享同一边界，外部来源未执行部分明确。

## 8. 必要用户行为验证

所有 fixture 均经过本线实际 renderer / adapter / action 入口；不能测试复制的业务逻辑或用源码字符串匹配代替行为。

| 层级 | 用户动作 / 边界 | 必须观察的结果 |
|---|---|---|
| fixture | 选文件/图片、引用、移除；一项失败、一项已登记。 | 各附件状态独立，取消不显示已发送，失败不被其他成功掩盖。 |
| fixture | 超出宿主大小、拒绝 MIME、任意路径/owner、字节与 ref 不一致。 | 实际适配拒绝并显示理由，不落到假成功或不受控路径。 |
| 真实应用测试环境 | 上传已知字节，经 Core 收纳和登记后授权重新读取。 | 完整 MaterialRef 有效，读回原件字节匹配，引用不是仅本地 object URL。 |
| 真实应用测试环境 | 带附件发往原会话，发送期间切换 UI，重载历史。 | 材料与正确原生消息/session 绑定，历史仍可读原件。 |
| 真实应用测试环境 | 取消未发送上传，模拟登记后响应未知并恢复。 | 临时状态准确，按既有回执/读取恢复；不重复发消息，不删除已发送材料。 |
| 真实应用测试环境 | 链接收取、签名预览、采纳/忽略及签名过期。 | snapshot/hash 和权限正确；回执可读，过期不伪装有效，重复卡片不外发。 |
| 外部 live | 获授权的代表性来源链接获取与原件预览。 | 真实来源/原件/派生状态分别记录；没有执行的来源或渠道不宣称已通过。 |

施工后应提供以下本线命令；当前脚手架/测试文件尚未建立，下面是待建立的调用形态，未执行：

```sh
python -m unittest discover -s tests/features/attachments -p 'test_*.py'
npx playwright test tests/features/attachments
```

若 I0 已选定其他现有 runner，登记等价且实际可运行的命令、工作目录与环境变量名称；不为本文另造测试框架。外部 live 单列必要授权与服务条件，不在日志保存凭据。

## 9. 真依赖与并行边界

| 条件 | 本线实际要求 |
|---|---|
| `start_requires` | upload/staging、完整 MaterialRef、阶段回执及消息引用契约固定即可，可用受控临时文件并行。 |
| `integration_requires` | U07/I0 可信上传挂载、Core adopt_original/MaterialRegistry/原件授权读取可用，U01 发送桥和既有 LinkHost 接线。 |
| `acceptance_requires` | 隔离私有 staging/材料存储、真实测试会话与原件读回；外部链接来源/签名宿主只约束相应 live 节点，U10 可先用本线 fixture。 |

- 其他前端页面未 `ACCEPTED` 不等于后端不可调用；冻结契约和 fixture 足够即可开始本线施工。
- 只阻塞缺少真实提供者的接线/验收节点。相同根因两轮没有新证据时报告最小解除条件，其余就绪工作继续。

## 10. 交付条件与结束标准

- 本节是后续功能交付标准；当前指导 PR 不勾选、不宣称功能完成。
- 上述承诺交互和分配的直接复用接线可在真实应用入口操作，刷新与回读符合权威状态。
- 必要 companion PR 与实际使用 head 已关联；保留原修复 owner 和已有可复用证据。
- 每份回执记录候选 SHA、环境层级、实际命令、expected / actual / evidence 和未验证边界；未执行验收不写 PASS。
- 完成本线及直接受影响检查，保留既有必需 CI；一次有范围审查集中返回问题，修复后仅检查差量和受影响路径。
- 不以禁用/隐藏承诺按钮、只读替代写动作、吞异常、skip 或弱化断言换取完成。
- 回退有意义提交；持久数据走兼容回退，已产生外部效果依据真实取消/补偿回执处理。
- 向 C0/I0 交付代码、接线需求、必要组合场景、证据位置和具体未验证部分；原完成定义满足后停止扩展。
