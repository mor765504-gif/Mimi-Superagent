# EBOOKS：中英文电子书搜索、获取、核验与交付

状态：已批准未施工。该能力位于「勤俭持家的秘秘」窗口，与机票并列；它不是 research-agent-v2 的论文检索，也不自动进入 secretary-school 学习。

## 1. 用户目标

用户可以给出：
- 书名；
- 作者；
- ISBN；
- 中文译名；
- 译者；
- 出版社/年份；
- 封面或上传文件；
- “英文原版 / 中文版 / 繁体版 / EPUB / PDF”等偏好。

系统要完成：

    识别作品
      -> 解析具体版本
      -> 多来源搜索
      -> 区分可访问方式
      -> 获取选中文件
      -> 校验格式/身份/完整度
      -> 交付到当前授权窗口
      -> 用户可在 Apple Books 打开

“书目存在”“网页可访问”“可以下载”“文件可解析”“版本正确”“内容完整”“用户已收到”必须是不同状态。

## 2. 建议目录

    adapters/ebook_acquire/
      __init__.py
      contracts.py
      mcp_server.py
      service.py
      identity.py
      worker.py
      delivery.py
      sources/
        base.py
        open_library.py
        internet_archive.py
        web.py
      tests/

    adapters/resources/
      download.py
      pdf_verify.py
      epub_verify.py
      safe_paths.py
      tests/

Core 侧只增加最少的 resource/ebook 状态与 socket 操作，不建 ebook.sqlite。

## 3. 对外工具

初版四个 MCP 工具。

### find_ebooks

输入 request：
- title
- author?
- isbn?
- original_title?
- languages[]
- formats[]
- translator?
- publisher?
- year?
- edition_preference?
- request_key（可信入口注入）

返回：
- request_id
- normalized work
- edition candidates
- source coverage
- acquisition candidates
- unresolved ambiguities
- status

### get_ebook_request

输入：
- request_id
- view: summary | candidates | sources | history

只读当前 owner/profile 允许的请求。

### acquire_ebook

输入：
- request_id
- candidate_id
- expected_candidate_version
- request_key

返回：
- access status
- artifact_id（若取得）
- verification status
- next user action（若需要登录、借阅、购买等）

### deliver_ebook

输入：
- artifact_id
- target=current_chat
- request_key

只交付已经存在、范围匹配的 artifact。发送回执和“用户设备已打开 Books”分开。

## 4. 作品、版本、文件三层

### Work

记录：
- work_id
- canonical title
- original title
- author(s)
- known title aliases
- source refs

### Edition

记录：
- edition_id
- work_id
- language/script
- translator
- publisher
- publication year
- edition statement
- ISBN
- source refs

不同译者、不同出版社、不同年份不能只按中文标题合并。没有 ISBN 的旧书仍可形成 edition candidate。

### Artifact

记录：
- artifact_id
- edition_id 或 identity_uncertain
- source_id
- source locator
- media type
- bytes
- sha256
- format_integrity
- identity_status
- completeness_status
- private blob ref
- acquired_at
- verification refs

一个 edition 可以有 PDF 和 EPUB 两个 artifact。同一 sha256 不重复保存字节，但不同用户授权/请求的关系仍分开。

## 5. Core 状态

优先复用现有 jobs、blobs、receipts 和 source/evidence 语义。

新增最少表/记录：
- resource_requests：需求、owner/profile、状态、版本、job id、结果摘要；
- resource_artifacts：artifact 元数据与 blob 引用；
- ebook candidate 细节可先作为 request 的版本化 JSON 保存；只有真实查询需求证明需要时再拆表。

新增 Core socket op 可命名 resource，并提供 CoreClient.resource(operation,args)。

建议 operation：
- start_ebook_request
- read_ebook_request
- record_source_result
- record_candidates
- prepare_acquisition
- adopt_artifact
- record_verification
- record_delivery
- cancel_request

迁移版本必须在 P0 完成 schema8 集成后取得下一个空闲号，绝不能重新创建另一个 schema_v8.sql。

## 6. 书目解析流程

第一步优先 API，不让 Luna凭常识编 ISBN。

    user request
      -> normalize title/author/isbn
      -> metadata source query
      -> source candidates
      -> Luna entity_resolve（仅在别名/译名/候选歧义时）
      -> deterministic merge
      -> Work / Edition candidates

Luna可以：
- 判断两个别名是否很可能指向同一作品；
- 比较出版社/译者/年份；
- 标出冲突或缺失；
- 生成后续搜索变体。

Luna不能：
- 无来源发明 ISBN；
- 把自己知道的出版社写成 confirmed；
- 只凭书名认定版本一致。

## 7. 首批来源

### Open Library

职责：
- 作品、作者、版本、ISBN、语言等书目候选；
- 提供相关访问指针。

它不是“全文下载成功”的证据。分页、work/edition 层级和字段语义以实际 API 回执测试。

### Internet Archive

职责：
- item 搜索；
- item metadata；
- files list；
- 仅获取明确选中的一个候选文件。

不得调用“下载整个 item”作为默认行为。客户端版本锁定到已验证且不受已知目录穿越问题影响的版本；远端 filename 必须经安全路径处理。

### Public web

职责：
- 发现出版社、作者主页、OAPEN/机构开放资源等入口；
- 找中文或其他语言的合法访问页；
- 提供来源候选给后续实际核对。

公网搜索结果不能直接变成 artifact。

### Shelfmark / Calibre

Shelfmark 当前作为源码和产品能力参考，不是第一版强制生产依赖。只有 P4 小型评估证明其明确 API、资源成本和来源模型适合时，才作为某些 source adapter 的后端。不要因为 UI 很完整就部署第二套书库平台。

Calibre 初版不是书库。只有实际样本需要格式转换/元数据处理时才引入对应 CLI。转换产物是新 artifact，不覆盖原文件。

## 8. AccessKind

每个 source candidate 必须标：
- direct_download
- borrow
- preview
- purchase
- login_required
- metadata_only
- unknown

access_kind 是来源实际提供的访问方式，不等于版权判断。系统不绕过验证码、DRM、付费墙或借阅规则。需要用户登录/购买时返回入口和原因，而不是说“资源不存在”。

对受版权保护的书，自动化只处理来源明确提供且用户有权访问的文件/借阅；不接入影子图书馆作为自动下载源。

## 9. 下载安全

下载器：
- 只允许 HTTP(S)；
- 每次重定向重新验证目标；
- 拒绝 loopback、private、link-local 和明显内部地址；
- 临时文件写入受控目录；
- 远端文件名不直接变成本地路径；
- 初版单文件上限建议 100 MiB，可由用户针对具体任务放宽；
- 重定向最多 5 次；
- 初版总下载时间建议 120 秒；
- 失败/取消不 adopt artifact；
- 下载完成先 sha256，再由 Core 接纳到私有 blob。

超限返回 needs_user / resource_limit，不写成 not_found。

## 10. PDF 验证

format_integrity：
- 文件签名/解析器是否真的识别 PDF；
- 页数；
- parser error。

identity：
- 标题/作者；
- ISBN；
- 版权页出版社/年份/译者；
- 与目标 edition 的匹配依据。

completeness：
- 来源是否声明 full/preview；
- 目录、正文起点、结尾是否存在；
- 明显页数异常；
- 无足够证据时 unknown。

PDF 能打开不等于 full。

扫描 PDF 只有在缺文本且身份/完整度确实需要时，按必要页使用视觉/OCR；默认不整本 OCR。

## 11. EPUB 验证

先用 zip 安全检查：
- 条目数上限；
- 解压总量上限，初版建议 512 MiB；
- 拒绝 ../、绝对路径和路径穿越；
- mimetype；
- META-INF/container.xml；
- OPF；
- manifest/spine 引用。

再读元数据和少量正文用于 identity/completeness。损坏 spine、HTML 登录页伪装 EPUB、解压炸弹都必须拒绝。

## 12. 用户上传与 Lark 交付

用户上传 PDF/EPUB：
- 先由实际 Lark/Hermes 文件事件取得 message/file resource；
- 生成可信 material/artifact handle；
- 模型只看到 handle，不接收任意本机路径。

如果当前 Lark 封装已有文件上传/发送能力，复用它；若只支持卡片，增加窄接口：
- upload_document
- send_document

不要给主 Agent terminal 权限来“解决文件发送”。

交付：
- 优先直接发送 Lark 文件；
- 若复用私有限时下载服务，链接必须绑定 artifact、owner、过期时间并可撤销；
- 签名不得写日志；
- 发送结果未知时先查询/回读，不能盲目再发一份。

Apple Books 第一版验收：
- 用户在 iPhone/iPad/macOS 能打开收到的 EPUB/PDF；
- 可以使用“在 Books 中打开”。
不承诺服务器直接向 Apple Books 库写入。

## 13. 与 secretary-school 的边界

find/acquire/deliver 完成后：
- artifact 只属于资源库；
- 不自动 enroll；
- 不自动创建 learning notes；
- 不自动创建 Skill。

只有用户明确“把这本给你学”“以后按这本的方法做”等学习授权，secretary-school 才能建立 source grant。

## 14. 中英文验收

P4 不能只拿一本 Project Gutenberg 英文书宣布完成。

最少测试集：
1. 英文开放电子书：验证下载与格式链；
2. 中文简体社科书：验证中文 title/author/edition 召回；
3. 有两个不同中文译本的作品：不能错误合并译者；
4. 英文原版 + 中文版：work 关联正确但 edition 分开；
5. 预览/借阅页：不能写成 direct_download；
6. 损坏 PDF/EPUB；
7. 同名不同作者；
8. 同一文件 hash 的重复请求；
9. 取消后迟到下载不能自动交付。

分别记录：
- work recall
- edition correctness
- artifact acquired
- identity matched
- completeness
- delivery

不要只给一个“搜索成功率”。

## 15. 回滚

关闭 ebook MCP、停止未完成 jobs、阻止新交付。保留：
- 已下载 artifact；
- 已有请求历史；
- verification；
- delivery receipts。

回滚代码不能删除用户已经取得的文件或把 unknown 状态重写成失败。