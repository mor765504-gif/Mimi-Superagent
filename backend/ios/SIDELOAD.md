# Mimi iOS 7 天免费自签名内测安装指南（iPhone 18 Pro 适配版）

## 面向 iPhone 18 Pro 的打包配置

- **设备目标与版本**：`TARGETED_DEVICE_FAMILY = "1"`（iPhone 专属交付）、`IPHONEOS_DEPLOYMENT_TARGET = 17.0`、`MARKETING_VERSION = 1.8.0`（`CFBundleVersion = 1800`）。
- **屏幕方向与本地网络**：`Info.plist` 支持竖屏与左右横屏（`UIInterfaceOrientationPortrait` / `LandscapeLeft` / `LandscapeRight`），并启用 `NSAllowsLocalNetworking = true`（保持 `NSAllowsArbitraryLoads = false`）与 `NSLocalNetworkUsageDescription`，方便连接自部署/局域网秘秘后端。
- **原生聊天与多 Agent 状态**：保留 `MultiAgentActivityModel.swift`、`MultiAgentActivityView.swift`、7 套 `Mimi-wanzi-*.imageset` 表情资源以及 `Bundle Mimi WebAssets` 构建阶段脚本。

## 原生聊天和执行设备

从 iPhone 的“连接工作区”登录已启用 HTTPS 的秘秘实例。聊天、会话侧栏、发送、停止、历史回读与图片查看由 SwiftUI 实现；附件和其他高级能力继续从工作区进入。发送按钮使用已选 A 版图标，主题色和深浅显示分别设置。

配对成功后，在目标会话的“选择执行设备”里选中 Mac 授权的 TextEdit 窗口。手机只能看到当前会话有效的授权。主机需要先提供受信任的 HTTPS 证书、明确绑定地址，并通过私有窗口授权选中具体文稿；授权到期或撤销后不再返回该截图。当前的单窗口授权配置与格式见 [desktop_window_grant.py](../deploy/mimi_cli/desktop_window_grant.py)。

无需付费 \$99 Apple Developer 账号，只需一个普通免费 Apple ID 即可在自己的 iPhone 18 Pro 上自签安装并试用（每 7 天免费续签一次）。

## 第一步：获取 `Mimi-1.8.0-unsigned.ipa`（或打包 Source + WebAssets 归档）

1. **最推荐：Codemagic 免费云端 macOS 构建（支持私有仓库，每月 500 分钟 Mac M2 免费额度）**
   - 注册并连接 GitHub 仓库 `assisthub`（仓库根目录已自带 [codemagic.yaml](../codemagic.yaml)）。
   - 选择目标分支与工作流 **`Mimi iOS Unsigned IPA (iPhone 18 Pro / 7-Day Sideload)`**，点击 Start build。
   - 构建完成后在 Artifacts 直接下载 `Mimi-1.8.0-unsigned.ipa`（及 `SHA256SUMS.txt`）。
2. **备选 A：本机无完整 Xcode 时先导出可独立构建的 Source + WebAssets 包**
   - 如果当前 Mac 仅安装 Command Line Tools 而未安装 `Xcode.app` / `iphoneos` SDK，直接构建 `.ipa` 会按 fail-closed 原则如实返回 `WAIT_HOST_XCODE_SDK`（不会伪造产物）。
   - 可先运行以下命令生成不含 `.git`、已预置 `ios/WebAssets` 与完整 `Mimi.xcodeproj` 的可迁移构建包：
     ```bash
     bash ios/scripts/build_unsigned_ipa.sh --stage-source-bundle ios/build/source-bundle
     ```
   - 产物为 `ios/build/source-bundle/mimi-vnext18-ios-iphone18pro-source.tar.gz` 与 `SHA256SUMS.txt`。解压到任意装有完整 `Xcode.app` 的 Mac 后，直接执行：
     ```bash
     bash ios/scripts/build_unsigned_ipa.sh
     ```
     即可产出 `ios/build/unsigned-ipa/Mimi-1.8.0-unsigned.ipa`。
3. **备选 B：任何装有完整 Xcode 的 Mac / 外接硬盘**
   ```bash
   bash ios/scripts/build_unsigned_ipa.sh
   ```
   产物在 `ios/build/unsigned-ipa/Mimi-1.8.0-unsigned.ipa`。
4. **备选 C：GitHub Actions（账户账单限制解除后）**
   - 在仓库 Actions 中手动触发 `iOS TestFlight` 工作流并保持 `build_unsigned_ipa=true`，从 Artifact 下载 `mimi-ios-unsigned-ipa`。

## 第二步：用免费 Apple ID 自签装到 iPhone 18 Pro

### 方式 1：Sideloadly（Mac / Windows 最简单，30 秒装好）
1. 在 Mac/Windows 安装 [Sideloadly](https://sideloadly.io/) 并用数据线连接 iPhone 18 Pro。
2. 把 `Mimi-1.8.0-unsigned.ipa` 拖入 Sideloadly。
3. 输入你的普通免费 Apple ID，点击 **Start**。
4. 第 7 天前连一次电脑点 **Start**（或开启 Sideloadly Wi-Fi 自动续签）即可继续使用。

### 方式 2：AltStore / SideStore（适合同一 Wi-Fi 自动续签）
1. 按 AltStore / SideStore 官方指引先把商店装到 iPhone 18 Pro。
2. 把 `Mimi-1.8.0-unsigned.ipa` 传到手机「文件」里，在 AltStore/SideStore 中打开安装；后续可自动每 7 天续签一次。

## 第三步：首次打开手机系统设置 & 连接后端

1. 安装后第一次打开前，在 iPhone 18 Pro 上依次开启：
   - **设置 -> 通用 -> VPN 与设备管理** -> 信任你的 Apple ID 开发者证书。
   - **设置 -> 隐私与安全性 -> 开发者模式** -> 打开（仅首次需要，需重启一次手机）。
2. 打开「秘秘」，点右上角连接图标，填入你的 **HTTPS 远程后端地址**（支持公网或局域网自部署地址）与访问密码即可在手机上完整使用（未连远程后端时也会先加载内置前端界面）。

## 注意事项与后续转正路径
- 免费 Apple ID 同一设备最多同时安装 **3 个**自签 App，单次签名有效期 **7 天**。
- 后续开通付费 Apple Developer 账号准备发正式内测时，不需要改代码，直接按 [TESTFLIGHT.md](../docs/plans/2026-11-28-v18-ios-testflight-motion/TESTFLIGHT.md) 用 Xcode Cloud 或 `bash ios/scripts/testflight_local.sh --upload` 即可切换为 90 天有效期 TestFlight 分发。
