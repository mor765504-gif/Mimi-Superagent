# V18 TestFlight · 内部测试发布闭环

状态：全部待执行。依据 2026-11-28 Apple 官方英文文档：自 2026-04-28 上传 iOS/iPadOS App Store Connect 需 Xcode 26+ 与 iOS/iPadOS 26 SDK；部署最低 OS 与编译 SDK 分开，实际 deployment target 根据已有产品、设备和依赖确定，不擅自锁定。自 2026-09-09 平台上传最低支持为 iOS 13（并不表示 Mimi 必须兼容 iOS 13）。内部测试用户为授权 App Store Connect 用户，构建有效期最长90天；内部首版与外部 Beta Review 分开，不把上传成功当可安装。

## A. 预检（不要要求用户重复复制指令）

C0/M07 在已授权 Mac/Xcode 或已有受权 macOS runner/Xcode Cloud 环境只读核实：
- Xcode 26+、iOS 26 SDK、真实 Xcode project/workspace、shared iOS scheme、clean checkout 与固定 candidate SHA；如本地已有工程先纳入来源锁；否则按 README M01 实施。禁止将 AppKit target 或 macOS 二进制改名冒充 iOS app。
- Apple Developer Program/team、真实 App ID/Bundle ID、已存在 App Store Connect record、有效分发签名/provisioning、发布角色、当前 version 与 build number、已授权测试组和用户；不存在的资源仅在授权范围内创建。若一次性账户登录/协议/2FA 必须本人完成，精确告知缺的单项；不要求转发密码、验证码或 .p8 内容到对话。凭据仅由宿主 Keychain/受控 secrets/ASC API 绑定读取；GitHub 不提交任何密钥或 profile。
- 可在线访问的真实 TLS 远程宿主、用户自己的账户与真实数据；另设隔离测试账户/环境执行故障注入，不用真实用户外部操作做 destructive test。核对签名 endpoint、权限、身份与 T0 真实可用性。不能用裸 localhost、临时 demo、无效域名或关闭 ATS 来冒充产品可用。
- App 图标、名称/本地化、启动界面、Info.plist 用途说明与实际 entitlements，版本锁、隐私数据/第三方 SDK/required-reason API 审查、PrivacyInfo.xcprivacy（按实际适用性）、隐私政策、加密出口合规问题及必要材料、测试说明/支持与反馈邮箱。记录实际确认项；不默认填加密豁免、隐私声明或 Apple 审核答案。若支持账户创建/其他审核条款，按实际功能核对相应要求。

- [RELEASE_READINESS.md](RELEASE_READINESS.md) RR01–RR06 必须纳入内测界面/发行验收：删除普通用户面工程字样及调试信息，保留真实失败和授权，统一测试版提示与免责声明，关于/隐私/条款/反馈可达。正式 App Store 不以测试版横幅、占位文本替代产品完整性；正式主体、数据流、链接、审核元数据按实际确认。

## B. 构建与发布

以实际项目、scheme、配置和批准签名为准。以下命令是宿主施工步骤示例，不是声称已执行的回执：
```sh
xcodebuild -version
xcodebuild -showsdks
xcodebuild -list -project "$MIMI_IOS_PROJECT"
xcodebuild -project "$MIMI_IOS_PROJECT" -scheme "$MIMI_IOS_SCHEME" -showBuildSettings
xcodebuild -project "$MIMI_IOS_PROJECT" -scheme "$MIMI_IOS_SCHEME" \
  -configuration Release -destination 'generic/platform=iOS' \
  -archivePath "$APPROVED_ARCHIVE_PATH" archive
```
实际 tests 先对指定 iPhone/iPad simulator + 真机运行；设置 clean DerivedData/构建环境、测试证据、前端包及源映射，签名/归档必须最终实际源。Root 使用批准的 Xcode Organizer / Xcode Cloud / Transporter 或 App Store Connect API 上传，Xcode archive/export 方法按已装版本帮助与实际配置固定，避免把凭据放命令历史、日志。确认 codesign、archive/IPA SHA256、bundle id/version/build、SDK、实际 entitlements、dSYM；唯一 build number，失败/超时先查询 ASC build 与 processing 状态，不盲目重复创建/上传。保留失败日志和实际证据。已发布后继续记录构建生命周期，不输出假 invitation link。

建立/复用内部组（建议 Mimi Internal Alpha），验证本人已有授权的 Apple Account 为组员，将实际 processed/eligible build 分配，填写真实 What to Test（所选功能、已知限制、反馈方式）。首版只内部；外部测试/公开链接、邀请外部人员、Beta App Review 和 App Store 正式发行另按授权范围执行。若后续要外测，提前选可供外测的分发方式，不误用 Internal Only build。真机用 TestFlight 安装/更新、登录、运行并核对版本；无截图、build record 和真实操作回执不可标记安装完成。以后可由 T0 接收“发新内测版”、使用现有 release lane 自动触发受权构建/测试/上传，ASC 操作由已有权限控制。仅在实际签名/构建 host 和 ASC 通道配置后才启用常态自动发布；失败停止在明确阶段。

## C. 必需验收矩阵（NOT_RUN）
| ID | 独立证据 |
|---|---|
| IOS01 | 固定候选可 clean build、签名/entitlements/来源锁；不带开发凭据、fixture 或私有 KB。 |
| IOS02 | 正常 TestFlight 真机登录；正确 principal/profile/session，错误身份、撤权、失效 token、跨 origin、跨账户不得读取/执行。TLS 与 ATS 保持，Mac 本地登录原行为不回归。 |
| IOS03 | 真对话首轮/续聊/流式/取消、附件/下载/GenUI 真实动作及历史回读；现有 readback 机制与同一 Core，零重复 POST/副作用。 |
| IOS04 | Wi-Fi/蜂窝切换、网络中断、iOS 后台/退出/冷启动、服务端重启；已接受任务仍继续或诚实报告阻塞；复用游标/快照。 |
| IOS05 | T0 实装后，从手机发真实维护请求；用户不联系 agy；关闭客户端后实际宿主完成修复/验收/PR 并读回。T0 不可用时 UI 明确 NOT_AVAILABLE。 |
| IOS06 | 原生文件选取、分享、实际需要的录音/权限、系统通知（如已启用）及深链回到正确会话；拒绝权限不破坏基础聊天；通知从真实最终结果产生，不把 ACK 当完成。 |
| IOS07 | iPhone/iPad 实机/分屏/横竖屏/键盘、VoiceOver、Reduce Motion、MO01–09；同一构建内云雾蓝/静谧紫与深浅色独立四组合，默认兼容旧蓝色外观，主题切换/冷恢复及可访问性对比度实测；长任务/活动/GenUI 与原 Mac/Web 回归，性能证据见 MOTION。 |
| IOS08 | ASC 真实 build 上传、处理、内部组分配、真实 TestFlight 安装版本和日常用例完成。提交 build ID/版本、状态、组与脱敏安装证据；本项目没有已确认 Apple 账户或真实设备回执时保持 NOT_RUN。 |
| IOS09 | 新旧 build 升级保留会话/草稿/授权与原任务、不自动重发 UNKNOWN；暂停/撤回测试 build 及 backend 回滚策略验证。 |
| IOS10 | 双仓来源映射及既有 required、V17R、T0 等仍适用的门禁独立裁定。内测可用范围与完整 RC/生产状态分别报告；RR01–RR06 上架准备随适用渠道独立验收。 |

外部规则（Apple 官方）：
- https://developer.apple.com/help/app-store-connect/test-a-beta-version/testflight-overview/
- https://developer.apple.com/help/app-store-connect/manage-builds/upload-builds/
- https://developer.apple.com/help/app-store-connect/test-a-beta-version/add-internal-testers/
- https://developer.apple.com/help/app-store-connect/test-a-beta-version/invite-external-testers/
- https://developer.apple.com/news/upcoming-requirements/
- https://developer.apple.com/app-store/review/guidelines/ （重点 2.5.2、2.5.4、4.2 及实际适用条款）
- https://developer.apple.com/documentation/security/preventing-insecure-network-connections
- https://developer.apple.com/documentation/backgroundtasks/choosing-background-strategies-for-your-app

当前仅是静态施工指引。不得创建第二发布权威、擅自更改账户、生成虚假签名、降低原验收或先行部署。真正交付标准为用户能在 TestFlight 安装指定实际 build 并通过真产品场景，而非方案或模拟器截图。
