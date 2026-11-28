import AppKit
import CryptoKit
import Security
import WebKit
import Darwin
import UserNotifications

enum DeviceAttestationHook {
    static func capabilityStatus() -> [String: Any] {
        let seAvailable = SecureEnclave.isAvailable
        var hasAppIdEntitlement = false
        var appIdentifier: String? = nil
        var selfCode: SecCode?
        if SecCodeCopySelf(SecCSFlags(), &selfCode) == errSecSuccess, let code = selfCode {
            var staticCode: SecStaticCode?
            if SecCodeCopyStaticCode(code, SecCSFlags(), &staticCode) == errSecSuccess, let sCode = staticCode {
                var infoRef: CFDictionary?
                if SecCodeCopySigningInformation(sCode, SecCSFlags(rawValue: kSecCSSigningInformation), &infoRef) == errSecSuccess,
                   let info = infoRef as? [String: Any],
                   let ents = info[kSecCodeInfoEntitlementsDict as String] as? [String: Any],
                   let appId = ents["com.apple.application-identifier"] as? String, !appId.isEmpty {
                    hasAppIdEntitlement = true
                    appIdentifier = appId
                }
            }
        }
        let hardwareBacked = seAvailable && hasAppIdEntitlement
        let status = hardwareBacked ? "secure_enclave_entitled" : (seAvailable ? "keychain_software_fallback_no_app_id_entitlement" : "keychain_software_fallback")
        return [
            "secure_enclave_available": seAvailable,
            "app_id_entitled": hasAppIdEntitlement,
            "app_identifier": appIdentifier ?? "",
            "hardware_attested_storage": hardwareBacked,
            "status": status
        ]
    }

    static func signChallenge(_ challengePayload: String) -> [String: Any]? {
        let cap = capabilityStatus()
        let hardwareBacked = (cap["hardware_attested_storage"] as? Bool) == true
        let data = Data(challengePayload.utf8)
        if hardwareBacked, let seKey = try? SecureEnclave.P256.Signing.PrivateKey() {
            guard let sig = try? seKey.signature(for: data) else { return nil }
            return [
                "algorithm": "ecdsa-p256",
                "key_backing": "secure_enclave",
                "hardware_attested": true,
                "public_key_x963_b64": seKey.publicKey.x963Representation.base64EncodedString(),
                "signature_der_b64": sig.derRepresentation.base64EncodedString()
            ]
        }
        let softKey = P256.Signing.PrivateKey()
        guard let sig = try? softKey.signature(for: data) else { return nil }
        return [
            "algorithm": "ecdsa-p256",
            "key_backing": "keychain_software_fallback",
            "hardware_attested": false,
            "public_key_x963_b64": softKey.publicKey.x963Representation.base64EncodedString(),
            "signature_der_b64": sig.derRepresentation.base64EncodedString()
        ]
    }
}

final class App: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate, WKScriptMessageHandler, URLSessionTaskDelegate {
    var window: NSWindow!
    var web: WKWebView!
    var host: Process?
    var healthTimer: Timer?
    var configurationCheckPending = false
    var configurationResult: String?
    var nodeWarningShown = false
    let origin = URL(string: "http://127.0.0.1:18260/")!
    func applicationDidFinishLaunching(_ notification: Notification) {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = Bundle.main.object(forInfoDictionaryKey: "MimiHome") == nil && ProcessInfo.processInfo.environment["MIMI_HOME"] == nil ? .default() : .nonPersistent()
        config.userContentController.add(self, name: "mimiNotifications")
        config.userContentController.add(self, name: "mimiHost")
        let bridge = """
        (() => {
          let seq = 0, pending = {};
          window.__mimiNotifyResult = (id, allowed) => { if (pending[id]) { pending[id](allowed ? 'granted' : 'denied'); delete pending[id]; } };
          class MimiNotification {
            static permission = 'default';
            static requestPermission() { return new Promise(resolve => { const id = String(++seq); pending[id] = value => { MimiNotification.permission = value; resolve(value); }; window.webkit.messageHandlers.mimiNotifications.postMessage({op:'permission', id}); }); }
            constructor(title, options = {}) { if (MimiNotification.permission === 'granted') window.webkit.messageHandlers.mimiNotifications.postMessage({op:'show', title:String(title).slice(0,200), body:String(options.body || '').slice(0,1000)}); }
          }
          window.Notification = MimiNotification;
          window.__mimiHost = Object.freeze({
            platform: 'macos-wkwebview',
            contract: 'mimi-ui/1',
            openCapabilities(preset = '') {
              window.webkit?.messageHandlers?.mimiHost?.postMessage({op:'open_capabilities', preset:String(preset || '').slice(0, 16)});
            },
            activateBrowserApp(browserApp = 'ego_lite') {
              window.webkit?.messageHandlers?.mimiHost?.postMessage({op:'activate_browser', browser_app:String(browserApp || '').slice(0, 32)});
            },
            openManualFallback(url = '') {
              window.webkit?.messageHandlers?.mimiHost?.postMessage({op:'manual_fallback', url:String(url || '').slice(0, 256)});
            },
            probeDeviceAttestation() {
              window.webkit?.messageHandlers?.mimiHost?.postMessage({op:'device_capabilities'});
            }
          });
        })();
        """
        config.userContentController.addUserScript(WKUserScript(source: bridge, injectionTime: .atDocumentStart, forMainFrameOnly: true))
        web = WKWebView(frame: .zero, configuration: config)
        web.navigationDelegate = self
        web.uiDelegate = self
        window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1200, height: 800), styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        window.title = "Mimi"
        window.contentView = web
        window.center()
        window.makeKeyAndOrderFront(nil)
        let menu = NSMenu()
        let appItem = NSMenuItem(); menu.addItem(appItem)
        let appMenu = NSMenu(); appItem.submenu = appMenu
        appMenu.addItem(withTitle: "About Mimi / 关于秘秘", action: #selector(showAboutMimi), keyEquivalent: "")
        appMenu.addItem(NSMenuItem.separator())
        appMenu.addItem(withTitle: "Quit Mimi", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        if let aboutItem = appMenu.items.first { aboutItem.target = self }
        let viewItem = NSMenuItem(); menu.addItem(viewItem)
        let viewMenu = NSMenu(title: "View"); viewItem.submenu = viewMenu
        let reload = NSMenuItem(title: "Reconnect / Reload", action: #selector(reconnect), keyEquivalent: "r")
        reload.target = self; viewMenu.addItem(reload)
        let capabilities = NSMenuItem(title: "Capability Center / 能力中心", action: #selector(openCapabilityCenterMenu), keyEquivalent: "k")
        capabilities.keyEquivalentModifierMask = [.command, .shift]
        capabilities.target = self; viewMenu.addItem(capabilities)
        let setup = NSMenuItem(title: "Configure Mimi… / 配置秘秘…", action: #selector(configureHost), keyEquivalent: ","); setup.target = self; appMenu.addItem(setup)
        let start = NSMenuItem(title: "Start Mimi / 启动秘秘", action: #selector(startHarness), keyEquivalent: ""); start.target = self; appMenu.addItem(start)
        let logs = NSMenuItem(title: "Open Logs / 打开日志", action: #selector(openLogs), keyEquivalent: ""); logs.target = self; appMenu.addItem(logs)
        let restart = NSMenuItem(title: "Restart Mimi… / 重新启动秘秘…", action: #selector(restartHost), keyEquivalent: ""); restart.target = self; appMenu.addItem(restart)
        let stop = NSMenuItem(title: "Stop Mimi… / 停止秘秘…", action: #selector(stopHost), keyEquivalent: ""); stop.target = self; appMenu.addItem(stop)
        let tools = NSMenuItem(title: "Tools… / 工具…", action: #selector(configureTools), keyEquivalent: ""); tools.target = self; appMenu.addItem(tools)
        NSApp.mainMenu = menu
        startHarness()
        NSApp.activate(ignoringOtherApps: true)
    }
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.frameInfo.isMainFrame, message.frameInfo.securityOrigin.protocol == "http",
              message.frameInfo.securityOrigin.host == "127.0.0.1", message.frameInfo.securityOrigin.port == 18260,
              let body = message.body as? [String: String], let op = body["op"] else { return }
        if message.name == "mimiHost" {
            if op == "open_capabilities" {
                let preset = body["preset"] ?? ""
                guard ["", "cn", "global"].contains(preset) else { return }
                openCapabilityCenter(preset: preset)
            } else if op == "activate_browser" {
                guard body["browser_app"] == "ego_lite" else { return }
                activateMimiBrowser()
            } else if op == "manual_fallback", let raw = body["url"], let url = URL(string: raw) {
                handleMimiScheme(url)
            } else if op == "device_capabilities" {
                let status = DeviceAttestationHook.capabilityStatus()
                if let jsonData = try? JSONSerialization.data(withJSONObject: status),
                   let jsonText = String(data: jsonData, encoding: .utf8) {
                    DispatchQueue.main.async {
                        self.web.evaluateJavaScript("window.__mimiDeviceCapabilities = \(jsonText);")
                    }
                }
            }
            return
        }
        guard message.name == "mimiNotifications" else { return }
        if op == "permission", let id = body["id"], id.allSatisfy({ $0.isNumber }), id.count < 12 {
            UNUserNotificationCenter.current().requestAuthorization(options: [.alert, .sound]) { allowed, _ in
                DispatchQueue.main.async { self.web.evaluateJavaScript("window.__mimiNotifyResult(\"\(id)\", \(allowed ? "true" : "false"))") }
            }
        } else if op == "show", let title = body["title"], let text = body["body"] {
            UNUserNotificationCenter.current().getNotificationSettings { settings in
                guard settings.authorizationStatus == .authorized || settings.authorizationStatus == .provisional else { return }
                let content = UNMutableNotificationContent(); content.title = String(title.prefix(200)); content.body = String(text.prefix(1000))
                UNUserNotificationCenter.current().add(UNNotificationRequest(identifier: UUID().uuidString, content: content, trigger: nil))
            }
        }
    }
    @objc func openCapabilityCenterMenu() { openCapabilityCenter(preset: "") }
    func openCapabilityCenter(preset: String) {
        guard web?.url?.scheme == "http", web?.url?.host == "127.0.0.1", web?.url?.port == 18260 else { return }
        let arg = (preset == "cn" || preset == "global") ? "\"\(preset)\"" : "undefined"
        web.evaluateJavaScript("window.ui26CapabilityCenter?.open?.(\(arg))")
    }
    @objc func showAboutMimi() {
        let alert = NSAlert()
        alert.messageText = "秘秘 · Mimi 1.8.0 (Build 1800)"
        alert.informativeText = """
        此为测试版，部分功能仅供预览。
        AI 生成的信息需要结合实际情况进行甄别，重要内容请参考可靠来源进一步核实。

        Terms of Service & Privacy Policy: available in Settings -> About Mimi.
        Support: support@mimi.local
        """
        alert.addButton(withTitle: "OK / 确定")
        alert.beginSheetModal(for: window)
    }
    func activateMimiBrowser() {
        let candidates = [
            URL(fileURLWithPath: "/Applications/Mimi Browser.app", isDirectory: true),
            FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Applications/Mimi Browser.app", isDirectory: true),
            URL(fileURLWithPath: "/Applications/ego lite.app", isDirectory: true),
            FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Applications/ego lite.app", isDirectory: true)
        ]
        guard let appURL = candidates.first(where: { FileManager.default.fileExists(atPath: $0.path) }) else {
            message("Mimi Browser was not found. Install or open Mimi Browser manually, complete verification, then click Resume. / 未找到 Mimi Browser，请手动打开完成后点击继续。")
            return
        }
        let cfg = NSWorkspace.OpenConfiguration()
        cfg.activates = true
        NSWorkspace.shared.openApplication(at: appURL, configuration: cfg) { _, error in
            if error != nil {
                DispatchQueue.main.async {
                    self.message("Could not activate Mimi Browser. Switch to Mimi Browser manually to finish verification. / 无法唤起 Mimi Browser，请手动切换窗口完成验证。")
                }
            }
        }
    }
    func handleMimiScheme(_ url: URL) {
        guard url.scheme?.lowercased() == "mimi", url.host?.lowercased() == "settings",
              url.user == nil, url.password == nil, url.query == nil, url.fragment == nil else { return }
        let path = url.path
        guard path == "/capabilities" || path == "/plugins" || path == "/migration" || path.hasPrefix("/connections/") else { return }
        let tail = path.replacingOccurrences(of: "/connections/", with: "")
        if path.hasPrefix("/connections/") {
            guard !tail.isEmpty, tail.count <= 48, tail.allSatisfy({ $0.isLetter || $0.isNumber || $0 == "_" || $0 == "-" }) else { return }
        }
        openCapabilityCenter(preset: "")
    }
    var dataRoot: URL {
        let override = (Bundle.main.object(forInfoDictionaryKey: "MimiHome") as? String) ?? ProcessInfo.processInfo.environment["MIMI_HOME"]
        if let path = override { return URL(fileURLWithPath: path.hasPrefix("/") ? path : "/dev/null", isDirectory: true).standardizedFileURL }
        return FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/Mimi", isDirectory: true)
    }
    var sourceRoot: URL { Bundle.main.resourceURL!.appendingPathComponent("source", isDirectory: true) }
    var frontendRoot: URL { sourceRoot.appendingPathComponent("frontend", isDirectory: true) }
    var backendRoot: URL {
        let paired = sourceRoot.appendingPathComponent("backend", isDirectory: true)
        return FileManager.default.fileExists(atPath: paired.appendingPathComponent("deploy/mimi_cli/mimi_harness.py").path) ? paired : sourceRoot
    }
    func hasPairedUI26Assets() -> Bool {
        let fm = FileManager.default
        return fm.fileExists(atPath: backendRoot.appendingPathComponent("deploy/mimi_cli/mimi_harness.py").path)
            && fm.fileExists(atPath: frontendRoot.appendingPathComponent("server/app.py").path)
            && fm.fileExists(atPath: frontendRoot.appendingPathComponent("index.html").path)
            && fm.fileExists(atPath: frontendRoot.appendingPathComponent("web/shell/main.js").path)
    }
    var identityPath: URL { dataRoot.appendingPathComponent("host-identity.json") }
    func command(_ executable: String, _ arguments: [String]) -> String? {
        let p = Process(); p.executableURL = URL(fileURLWithPath: executable); p.arguments = arguments
        var environment = ProcessInfo.processInfo.environment; environment["PYTHONDONTWRITEBYTECODE"] = "1"; p.environment = environment
        let out = Pipe(); p.standardOutput = out; p.standardError = FileHandle.nullDevice
        do {
            try p.run()
            let timeout = DispatchWorkItem { if p.isRunning { p.terminate() } }
            DispatchQueue.global().asyncAfter(deadline: .now() + 15, execute: timeout)
            let data = out.fileHandleForReading.readDataToEndOfFile(); p.waitUntilExit(); timeout.cancel()
            guard p.terminationStatus == 0 else { return nil }
            return String(data: data, encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines)
        } catch { return nil }
    }
    func processStamp(_ pid: Int32) -> String? { command("/bin/ps", ["-p", String(pid), "-o", "lstart="]) }
    func savedPID() -> Int32? {
        guard let raw = try? Data(contentsOf: identityPath), let value = (try? JSONSerialization.jsonObject(with: raw)) as? [String: Any], let number = value["pid"] as? Int32, let stamp = value["started"] as? String, !stamp.isEmpty, processStamp(number) == stamp else { return nil }
        return number
    }
    func trustedListener() -> Bool {
        guard let pid = savedPID(), let owners = command("/usr/sbin/lsof", ["-nP", "-iTCP:18260", "-sTCP:LISTEN", "-t"]) else { return false }
        return owners.split(whereSeparator: { $0.isNewline }).map(String.init) == [String(pid)]
    }
    func toolsStatus() -> [String: Any]? {
        let python = dataRoot.appendingPathComponent("runtime/bin/python3").path
        let helper = Bundle.main.resourceURL!.appendingPathComponent("tools.py").path
        guard let text = command(python, [helper, "--home", dataRoot.path, "status"]),
              let raw = text.data(using: .utf8), let obj = (try? JSONSerialization.jsonObject(with: raw)) as? [String: Any] else { return nil }
        return obj
    }
    @objc func configureTools() {
        let state = toolsStatus(); let available = state?["tools"] as? [String: Any] ?? [:]
        let names = available.keys.sorted().joined(separator: ", ")
        let missing = (state?["required_missing"] as? [String] ?? ["node"]) + (state?["optional_missing"] as? [String] ?? [])
        let alert = NSAlert(); alert.messageText = "Tools / 工具"
        alert.informativeText = "Available / 已配置: \(names.isEmpty ? "—" : names)\nMissing / 未配置: \(missing.joined(separator: ", "))\nInteractive cards need Node.js. Choose the Node executable to configure it. Other tools can be configured with the package instructions. Restart Mimi if a feature is unavailable. / 交互卡片需要 Node.js。选择 Node 可执行文件进行配置；其他工具请按安装说明配置。如功能不可用，请重新启动秘秘。"
        alert.addButton(withTitle: "Choose Node / 选择 Node"); alert.addButton(withTitle: "Instructions / 安装说明"); alert.addButton(withTitle: "Close / 关闭")
        alert.beginSheetModal(for: window) { response in
            if response == .alertSecondButtonReturn { NSWorkspace.shared.open(Bundle.main.resourceURL!.appendingPathComponent("tool-help.html")); return }
            guard response == .alertFirstButtonReturn else { return }
            let panel = NSOpenPanel(); panel.canChooseFiles = true; panel.canChooseDirectories = false; panel.allowsMultipleSelection = false
            panel.beginSheetModal(for: self.window) { selected in
                guard selected == .OK, let path = panel.url?.path else { return }
                let python = self.dataRoot.appendingPathComponent("runtime/bin/python3").path
                let helper = Bundle.main.resourceURL!.appendingPathComponent("tools.py").path
                if self.command(python, [helper, "--home", self.dataRoot.path, "configure", "--tool", "node="+path]) != nil {
                    self.message("Node is configured. Restart Mimi to use it. / Node 已配置，重新启动秘秘后生效。")
                } else { self.message("The selected file could not be configured. Choose a working Node executable. / 无法配置所选文件，请选择可运行的 Node。") }
            }
        }
    }
    @objc func stopHost() {
        guard let pid = savedPID(), trustedListener() else { message("Mimi is not running, or its local service cannot be verified. / 秘秘未运行，或无法确认本地服务身份。 "); return }
        let alert = NSAlert(); alert.messageText = "Stop Mimi? / 停止秘秘？"
        alert.informativeText = "Running tasks may be interrupted. Saved data will be kept. / 运行中的任务可能中断，已保存的数据会保留。"
        alert.addButton(withTitle: "Stop / 停止"); alert.addButton(withTitle: "Cancel / 取消")
        alert.beginSheetModal(for: window) { result in
            guard result == .alertFirstButtonReturn, self.savedPID() == pid, self.trustedListener() else { return }
            if kill(pid, SIGTERM) != 0 { self.message("Could not stop Mimi. Open Logs for help. / 无法停止秘秘，请打开日志查看。 ") }
        }
    }
    @objc func restartHost() {
        guard let pid = savedPID(), trustedListener() else { startHarness(); return }
        let alert = NSAlert(); alert.messageText = "Restart Mimi? / 重新启动秘秘？"
        alert.informativeText = "Running tasks may be interrupted. Saved data will be kept. / 正在运行的任务可能中断，已保存的数据会保留。"
        alert.addButton(withTitle: "Restart / 重新启动"); alert.addButton(withTitle: "Cancel / 取消")
        alert.beginSheetModal(for: window) { result in
            guard result == .alertFirstButtonReturn, self.savedPID() == pid, self.trustedListener() else { return }
            guard kill(pid, SIGTERM) == 0 else { self.message("Could not restart Mimi. Open Logs for help. / 无法重新启动，请打开日志查看。 "); return }
            self.waitForExit(pid: pid, attempt: 0)
        }
    }
    func waitForExit(pid: Int32, attempt: Int) {
        if savedPID() != pid { startHarness(); return }
        if attempt >= 80 { message("Mimi is still stopping. Open Logs and try again later. / 秘秘仍在停止，请打开日志并稍后重试。 "); return }
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { self.waitForExit(pid: pid, attempt: attempt + 1) }
    }
    @objc func openLogs() {
        let logs = dataRoot.appendingPathComponent("logs", isDirectory: true)
        do {
            try FileManager.default.createDirectory(at: logs, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
            let log = logs.appendingPathComponent("host.log")
            if !FileManager.default.fileExists(atPath: log.path) { _ = FileManager.default.createFile(atPath: log.path, contents: nil, attributes: [.posixPermissions: 0o600]) }
            NSWorkspace.shared.activateFileViewerSelecting([log])
        } catch { message("Could not open logs. / 无法打开日志。") }
    }
    @objc func configureHost() {
        let updating = configurationStatus() == "ready"
        let configURL = dataRoot.appendingPathComponent("config.json")
        let raw = (try? Data(contentsOf: configURL)).flatMap { try? JSONSerialization.jsonObject(with: $0) } as? [String: Any] ?? [:]
        let alert = NSAlert(); alert.messageText = updating ? "Change settings / 修改设置" : "Set up Mimi / 设置秘秘"
        alert.informativeText = "Choose openai, openrouter, anthropic, deepseek or google. The workspace must already exist. / 请输入 openai、openrouter、anthropic、deepseek 或 google；工作目录须已存在。"
        let stack = NSStackView(); stack.orientation = .vertical; stack.spacing = 8; stack.frame = NSRect(x: 0, y: 0, width: 440, height: 125)
        func field(_ placeholder: String) -> NSTextField { let f = NSTextField(); f.placeholderString = placeholder; f.widthAnchor.constraint(equalToConstant: 440).isActive = true; stack.addArrangedSubview(f); return f }
        let provider = field("Provider / 服务商"), model = field("Model / 模型"), workspace = field("Workspace path / 工作目录路径")
        provider.stringValue = "deepseek"; model.stringValue = "deepseek-flash"
        if updating { provider.stringValue = raw["provider"] as? String ?? ""; model.stringValue = raw["model"] as? String ?? ""; workspace.stringValue = raw["workspace"] as? String ?? ""; alert.informativeText += "\nLeave the key blank to keep it. Changes apply after a restart. / 密钥留空则保留，设置在重新启动后生效。" }
        let secret = NSSecureTextField(); secret.placeholderString = "Provider key / 服务商密钥"; secret.widthAnchor.constraint(equalToConstant: 440).isActive = true; stack.addArrangedSubview(secret)
        alert.accessoryView = stack; alert.addButton(withTitle: "Save / 保存"); alert.addButton(withTitle: "Cancel / 取消")
        alert.beginSheetModal(for: window) { response in
            guard response == .alertFirstButtonReturn else { return }
            let chosen = provider.stringValue.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
            guard ["openai", "openrouter", "anthropic", "deepseek", "google"].contains(chosen) else { self.message("Choose a supported provider and try again. / 请选择支持的服务商后重试。 "); return }
            let payload = ["provider": chosen, "model": model.stringValue, "workspace": workspace.stringValue, "credential": secret.stringValue]
            secret.stringValue = ""
            do {
                let proc = Process(); proc.executableURL = self.dataRoot.appendingPathComponent("runtime/bin/python3"); proc.currentDirectoryURL = self.sourceRoot
                proc.arguments = ["-c", "import json,sys; from deploy.mimi_cli.mimi_onboarding import Onboarding; getattr(Onboarding(sys.argv[1],sys.argv[2]),sys.argv[3])(json.load(sys.stdin))", self.dataRoot.appendingPathComponent("state").path, self.dataRoot.appendingPathComponent("config.json").path, updating ? "update" : "configure"]
                proc.environment = ["PATH": "/usr/bin:/bin", "HOME": NSHomeDirectory(), "PYTHONDONTWRITEBYTECODE": "1", "PYTHONPATH": self.backendRoot.path + ":" + self.backendRoot.path + "/core"]
                let input = Pipe(), output = Pipe(); proc.standardInput = input; proc.standardError = output
                try proc.run(); try input.fileHandleForWriting.write(contentsOf: JSONSerialization.data(withJSONObject: payload)); try input.fileHandleForWriting.close()
                let error = String(data: output.fileHandleForReading.readDataToEndOfFile(), encoding: .utf8) ?? ""; proc.waitUntilExit()
                guard proc.terminationStatus == 0 else {
                    if error.contains("configuration_already_started") { self.message("Mimi is already configured. Existing settings were kept. / 秘秘已配置，现有设置已保留。") }
                    else { self.message("Check all fields and the workspace, then try again. / 请检查所有项目和工作目录后重试。") }; return
                }
                self.configurationResult = "ready"
                if updating { self.message("Settings saved. They apply after you choose Restart Mimi; running tasks may be interrupted. / 设置已保存。选择重新启动秘秘后生效；运行中任务可能中断。") }
                else { self.startHarness() }
            } catch { self.message("Could not save settings. Open Logs for help. / 无法保存设置，请打开日志查看。") }
        }
    }
    func configurationStatus() -> String? {
        let script = "import sys; from deploy.mimi_cli.mimi_onboarding import Onboarding; print('ready' if Onboarding(sys.argv[1],sys.argv[2]).status()['configured'] else 'setup')"
        return command(dataRoot.appendingPathComponent("runtime/bin/python3").path, ["-c", "import sys; sys.path[:0]=[sys.argv[3],sys.argv[3]+'/core']; " + script, dataRoot.appendingPathComponent("state").path, dataRoot.appendingPathComponent("config.json").path, backendRoot.path])
    }
    @objc func startHarness() {
        let lock = open(dataRoot.appendingPathComponent(".host-launch.lock").path, O_CREAT | O_RDWR | O_NOFOLLOW | O_CLOEXEC, 0o600)
        guard lock >= 0 else { message("Mimi setup is incomplete. Complete installation, then try again. / 秘秘安装尚未完成，请完成安装后重试。 "); return }
        guard flock(lock, LOCK_EX | LOCK_NB) == 0 else { close(lock); DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { self.startHarness() }; return }
        defer { flock(lock, LOCK_UN); close(lock) }
        if !nodeWarningShown, FileManager.default.isExecutableFile(atPath: dataRoot.appendingPathComponent("runtime/bin/python3").path),
           (toolsStatus()?["required_missing"] as? [String] ?? ["node"]).contains("node") {
            nodeWarningShown = true
            let alert = NSAlert(); alert.messageText = "Interactive cards need Node.js / 交互卡片需要 Node.js"
            alert.informativeText = "Mimi can open, but interactive cards will be unavailable. Use Mimi > Tools to select Node.js, then restart. / 秘秘仍可打开，但交互卡片不可用。请在秘秘 > 工具中选择 Node.js，然后重新启动。"
            alert.addButton(withTitle: "Continue / 继续"); alert.beginSheetModal(for: window) { _ in self.startHarness() }; return
        }
        if let pid = savedPID() {
            if trustedListener() { reconnect(); return }
            waitForHost(pid: pid, attempt: 0); return
        }
        guard portIsFree() else { message("Mimi could not start because its local port is in use. Open Logs or try again after closing the other app. / 本地端口已被占用，请关闭其他应用后重试，或打开日志查看。 "); return }
        guard let configured = configurationResult else {
            guard !configurationCheckPending else { return }
            configurationCheckPending = true
            DispatchQueue.global(qos: .userInitiated).async {
                let status = self.configurationStatus()
                DispatchQueue.main.async {
                    self.configurationCheckPending = false
                    guard let status = status else { self.message("Mimi setup is incomplete. Complete installation, then try again. / 秘秘安装尚未完成，请完成安装后重试。 "); return }
                    self.configurationResult = status; self.startHarness()
                }
            }
            return
        }
        if configured == "setup" { configureHost(); return }
        guard configured == "ready" else { message("Mimi could not read its settings. Open Logs for help. / 秘秘无法读取设置，请打开日志查看。 "); return }
        let python = dataRoot.appendingPathComponent("runtime/bin/python3").path
        let state = dataRoot.appendingPathComponent("state").path, config = dataRoot.appendingPathComponent("config.json").path
        guard FileManager.default.isExecutableFile(atPath: python), hasPairedUI26Assets() else { message("Mimi setup is incomplete. Complete installation, then try again. / 秘秘安装尚未完成，请完成安装后重试。 "); return }
        do {
            let proc = Process(); proc.executableURL = URL(fileURLWithPath: python); proc.currentDirectoryURL = sourceRoot
            proc.arguments = ["-m", "deploy.mimi_cli.mimi_harness", "start", "--state-root", state, "--frontend-root", frontendRoot.path, "--config", config, "--port", "18260"]
            let inherited = ProcessInfo.processInfo.environment
            var env: [String: String] = [:]
            for key in ["HOME", "LANG", "LC_ALL", "TZ", "TMPDIR"] { if let value = inherited[key] { env[key] = value } }
            env["PATH"] = toolsStatus()?["path"] as? String ?? "/usr/bin:/bin:/usr/sbin:/sbin"
            if let cuaCmd = inherited["HERMES_CUA_DRIVER_CMD"], !cuaCmd.isEmpty {
                env["HERMES_CUA_DRIVER_CMD"] = cuaCmd
            } else {
                let bundledCua = dataRoot.appendingPathComponent("runtime/bin/cua-driver").path
                if FileManager.default.isExecutableFile(atPath: bundledCua) {
                    env["HERMES_CUA_DRIVER_CMD"] = bundledCua
                }
            }
            env["CUA_DRIVER_RS_TELEMETRY_ENABLED"] = "0"
            env["PYTHONDONTWRITEBYTECODE"] = "1"; env["PYTHONPATH"] = backendRoot.path + ":" + backendRoot.path + "/core"; proc.environment = env
            let logs = dataRoot.appendingPathComponent("logs", isDirectory: true); try FileManager.default.createDirectory(at: logs, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
            let log = logs.appendingPathComponent("host.log"); if !FileManager.default.fileExists(atPath: log.path) { _ = FileManager.default.createFile(atPath: log.path, contents: nil, attributes: [.posixPermissions: 0o600]) }
            let output = try FileHandle(forWritingTo: log); try output.seekToEnd(); proc.standardOutput = output; proc.standardError = output
            try proc.run(); host = proc
            guard let stamp = processStamp(proc.processIdentifier), !stamp.isEmpty else { proc.terminate(); throw NSError(domain: "Mimi", code: 1) }
            let data = try JSONSerialization.data(withJSONObject: ["pid": proc.processIdentifier, "started": stamp]); try data.write(to: identityPath, options: .atomic); try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: identityPath.path)
            waitForHost(pid: proc.processIdentifier, attempt: 0)
        } catch { message("Mimi could not start. Open Logs for help. / 秘秘启动失败，请打开日志查看。") }
    }
    func portIsFree() -> Bool {
        let fd = socket(AF_INET, SOCK_STREAM, 0); if fd < 0 { return false }; defer { close(fd) }
        var address = sockaddr_in(); address.sin_len = UInt8(MemoryLayout<sockaddr_in>.size); address.sin_family = sa_family_t(AF_INET)
        address.sin_port = in_port_t(18260).bigEndian; address.sin_addr = in_addr(s_addr: in_addr_t(0x7f000001).bigEndian)
        return withUnsafePointer(to: &address) { $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { Darwin.bind(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) == 0 } }
    }
    func waitForHost(pid: Int32, attempt: Int) {
        guard savedPID() == pid else { message("Mimi stopped. Open Logs, then try Start Mimi. / 秘秘已停止，请打开日志查看后重试。 "); return }
        if trustedListener() { reconnect(); return }
        if attempt >= 80 { message("Mimi is not ready. Open Logs, then try again. / 秘秘尚未就绪，请打开日志后重试。 "); return }
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { self.waitForHost(pid: pid, attempt: attempt + 1) }
    }
    func message(_ text: String) { let a = NSAlert(); a.messageText = text; a.beginSheetModal(for: window) }
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) { completionHandler(nil) }
    func readLocalPassword() throws -> String {
        let path = dataRoot.appendingPathComponent("state/authority/local-password").path
        let fd = open(path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC)
        guard fd >= 0 else { throw NSError(domain: "Mimi", code: 1) }; defer { close(fd) }
        var st = stat()
        guard fstat(fd, &st) == 0, (st.st_mode & S_IFMT) == S_IFREG, st.st_uid == getuid(), (st.st_mode & 0o077) == 0, st.st_size > 0, st.st_size <= 4096 else { throw NSError(domain: "Mimi", code: 2) }
        let data = FileHandle(fileDescriptor: fd, closeOnDealloc: false).readDataToEndOfFile()
        guard let password = String(data: data, encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines), !password.isEmpty else { throw NSError(domain: "Mimi", code: 3) }
        return password
    }
    func loginOwned(completion: @escaping (HTTPCookie?) -> Void) {
        guard trustedListener(), let password = try? readLocalPassword() else { completion(nil); return }
        var request = URLRequest(url: origin.appendingPathComponent("api/local-login"), cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 15)
        request.httpMethod = "POST"; request.setValue("application/json", forHTTPHeaderField: "Content-Type"); request.setValue("http://127.0.0.1:18260", forHTTPHeaderField: "Origin")
        request.httpBody = try? JSONSerialization.data(withJSONObject: ["password": password])
        let cfg = URLSessionConfiguration.ephemeral; cfg.httpCookieStorage = nil; cfg.httpShouldSetCookies = false; cfg.urlCache = nil; cfg.connectionProxyDictionary = [:]
        let session = URLSession(configuration: cfg, delegate: self, delegateQueue: nil)
        session.dataTask(with: request) { _, response, error in
            defer { session.finishTasksAndInvalidate() }
            let http = response as? HTTPURLResponse
            let headers = http?.allHeaderFields.reduce(into: [String: String]()) { result, item in if let k = item.key as? String, let v = item.value as? String { result[k] = v } } ?? [:]
            let cookies = HTTPCookie.cookies(withResponseHeaderFields: headers, for: self.origin).filter { $0.name == "ui26_session" && $0.value == password && $0.domain == "127.0.0.1" && $0.path == "/" && !$0.isSecure && $0.isHTTPOnly }
            guard error == nil, http?.statusCode == 200, http?.url == request.url, cookies.count == 1, self.trustedListener() else { completion(nil); return }
            completion(cookies[0])
        }.resume()
    }
    @objc func reconnect() {
        guard trustedListener() else { startHarness(); return }
        loginOwned { cookie in
            DispatchQueue.main.async {
                guard let cookie = cookie else { self.message("Could not sign in. Open Logs and choose Reconnect to try again. / 无法登录，请打开日志并选择重新连接重试。 "); return }
                self.web.configuration.websiteDataStore.httpCookieStore.setCookie(cookie) {
                    guard self.trustedListener() else { self.message("Mimi disconnected. Choose Start Mimi to try again. / 秘秘已断开，请选择启动秘秘重试。 "); return }
                    self.web.load(URLRequest(url: self.origin, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 15))
                }
            }
        }
    }
    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
    func webView(_ webView: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: Error) {
        window.title = "Mimi — disconnected"
        let alert = NSAlert(); alert.messageText = "Mimi is not connected / 未连接"
        alert.informativeText = "Start Mimi using the application menu, then choose View > Reconnect. / 从应用菜单启动秘秘后重新连接。"
        alert.addButton(withTitle: "OK"); alert.beginSheetModal(for: window)
    }
    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) { window.title = "Mimi" }
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = action.request.url else { decisionHandler(.cancel); return }
        if url.scheme == "http" && url.host == "127.0.0.1" && url.port == 18260 {
            if action.shouldPerformDownload { decisionHandler(.download) } else { decisionHandler(.allow) }
        } else if url.scheme?.lowercased() == "mimi" {
            handleMimiScheme(url); decisionHandler(.cancel)
        } else if action.navigationType == .linkActivated && ["http", "https"].contains(url.scheme?.lowercased() ?? "") {
            NSWorkspace.shared.open(url); decisionHandler(.cancel)
        } else { decisionHandler(.cancel) }
    }
    func webView(_ webView: WKWebView, decidePolicyFor response: WKNavigationResponse, decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        decisionHandler(response.canShowMIMEType ? .allow : .download)
    }
    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) { download.delegate = self }
    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) { download.delegate = self }
    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse, suggestedFilename: String, completionHandler: @escaping (URL?) -> Void) {
        let panel = NSSavePanel(); panel.nameFieldStringValue = suggestedFilename
        panel.beginSheetModal(for: window) { result in completionHandler(result == .OK ? panel.url : nil) }
    }
    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel(); panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.canChooseDirectories = parameters.allowsDirectories; panel.canChooseFiles = !parameters.allowsDirectories
        panel.beginSheetModal(for: window) { result in completionHandler(result == .OK ? panel.urls : nil) }
    }
}
if CommandLine.arguments.contains("--probe-mac-confidential") {
    let status = DeviceAttestationHook.capabilityStatus()
    if let data = try? JSONSerialization.data(withJSONObject: status, options: [.sortedKeys]),
       let text = String(data: data, encoding: .utf8) {
        print(text)
        exit(0)
    }
    exit(1)
}
if CommandLine.arguments.contains("--verify-local-login") {
    let verifier = App(); let semaphore = DispatchSemaphore(value: 0); var result = false
    verifier.loginOwned { cookie in
        guard let cookie = cookie else { semaphore.signal(); return }
        var request = URLRequest(url: verifier.origin.appendingPathComponent("api/context")); request.setValue("\(cookie.name)=\(cookie.value)", forHTTPHeaderField: "Cookie")
        let cfg = URLSessionConfiguration.ephemeral; cfg.httpCookieStorage = nil; cfg.connectionProxyDictionary = [:]
        let session = URLSession(configuration: cfg, delegate: verifier, delegateQueue: nil)
        session.dataTask(with: request) { data, response, error in
            defer { session.finishTasksAndInvalidate(); semaphore.signal() }
            guard error == nil, (response as? HTTPURLResponse)?.statusCode == 200, let data = data,
                  let json = (try? JSONSerialization.jsonObject(with: data)) as? [String: Any],
                  let auth = json["auth"] as? [String: Any] else { return }
            result = (auth["authenticated"] as? Bool) == true
        }.resume()
    }
    _ = semaphore.wait(timeout: .now() + 30)
    print(result ? "AUTHENTICATED" : "LOGIN_FAILED")
    exit(result ? 0 : 1)
}
let app = NSApplication.shared
let delegate = App(); app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
