import AppKit
import WebKit
import Darwin
import UserNotifications

final class App: NSObject, NSApplicationDelegate, WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate, WKScriptMessageHandler {
    var window: NSWindow!
    var web: WKWebView!
    var host: Process?
    var healthTimer: Timer?
    let origin = URL(string: "http://127.0.0.1:18260/")!
    func applicationDidFinishLaunching(_ notification: Notification) {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .default()
        config.userContentController.add(self, name: "mimiNotifications")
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
        appMenu.addItem(withTitle: "Quit Mimi", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        let viewItem = NSMenuItem(); menu.addItem(viewItem)
        let viewMenu = NSMenu(title: "View"); viewItem.submenu = viewMenu
        let reload = NSMenuItem(title: "Reconnect / Reload", action: #selector(reconnect), keyEquivalent: "r")
        reload.target = self; viewMenu.addItem(reload)
        let setup = NSMenuItem(title: "Configure Mimi… / 配置秘秘…", action: #selector(configureHost), keyEquivalent: ","); setup.target = self; appMenu.addItem(setup)
        let start = NSMenuItem(title: "Start Mimi / 启动秘秘", action: #selector(startHarness), keyEquivalent: ""); start.target = self; appMenu.addItem(start)
        NSApp.mainMenu = menu
        if FileManager.default.fileExists(atPath: sourceRoot.appendingPathComponent("backend/deploy/mimi_cli/mimi_harness.py").path) {
            let path = dataRoot.appendingPathComponent("config.json")
            if let raw = try? Data(contentsOf: path), let config = (try? JSONSerialization.jsonObject(with: raw)) as? [String: Any],
               ["provider", "model", "workspace", "provider_key_file"].contains(where: { (config[$0] as? String ?? "").isEmpty }) {
                configureHost()
            } else { startHarness() }
        } else { reconnect() }
        NSApp.activate(ignoringOtherApps: true)
    }
    func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.frameInfo.isMainFrame, message.frameInfo.securityOrigin.protocol == "http",
              message.frameInfo.securityOrigin.host == "127.0.0.1", message.frameInfo.securityOrigin.port == 18260,
              let body = message.body as? [String: String], let op = body["op"] else { return }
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
    var dataRoot: URL { FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/Mimi", isDirectory: true) }
    var sourceRoot: URL { Bundle.main.resourceURL!.appendingPathComponent("source", isDirectory: true) }
    @objc func configureHost() {
        let config = dataRoot.appendingPathComponent("config.json")
        guard let raw = try? Data(contentsOf: config), var values = (try? JSONSerialization.jsonObject(with: raw)) as? [String: Any] else {
            message("Mimi setup is incomplete. Install the runtime and pinned kernel first. / Mimi 安装尚未完成，请先安装运行时和固定版本内核。")
            return
        }
        let alert = NSAlert(); alert.messageText = "Configure Mimi / 配置秘秘"
        alert.informativeText = "Enter the provider, model and workspace. Leave the key blank to keep the existing key. / 填写供应商、模型和工作目录；密钥留空则保留原值。"
        let stack = NSStackView(); stack.orientation = .vertical; stack.spacing = 8; stack.frame = NSRect(x: 0, y: 0, width: 440, height: 125)
        func field(_ placeholder: String, _ key: String) -> NSTextField { let f = NSTextField(string: values[key] as? String ?? ""); f.placeholderString = placeholder; f.widthAnchor.constraint(equalToConstant: 440).isActive = true; stack.addArrangedSubview(f); return f }
        let provider = field("Provider / 供应商", "provider"), model = field("Model / 模型", "model"), workspace = field("Workspace / 工作目录", "workspace")
        let secret = NSSecureTextField(); secret.placeholderString = "Provider key / 供应商密钥"; secret.widthAnchor.constraint(equalToConstant: 440).isActive = true; stack.addArrangedSubview(secret)
        alert.accessoryView = stack; alert.addButton(withTitle: "Save / 保存"); alert.addButton(withTitle: "Cancel / 取消")
        alert.beginSheetModal(for: window) { response in
            guard response == .alertFirstButtonReturn else { return }
            do {
                values["provider"] = provider.stringValue; values["model"] = model.stringValue; values["workspace"] = workspace.stringValue
                if !secret.stringValue.isEmpty {
                    let keys = self.dataRoot.appendingPathComponent("credentials", isDirectory: true)
                    try FileManager.default.createDirectory(at: keys, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
                    let key = keys.appendingPathComponent("provider-key")
                    try Data(secret.stringValue.utf8).write(to: key, options: .atomic)
                    try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: key.path); values["provider_key_file"] = key.path
                }
                let encoded = try JSONSerialization.data(withJSONObject: values, options: [.prettyPrinted, .sortedKeys])
                try encoded.write(to: config, options: .atomic)
                try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: config.path)
                self.startHarness()
            } catch { self.message("Could not save Mimi configuration. / 无法保存配置。") }
        }
    }
    @objc func startHarness() {
        if host?.isRunning == true { reconnect(); return }
        guard portIsFree() else { message("Port 18260 is already in use. Reconnect only to your trusted Mimi instance. / 端口已占用，请确认是可信的 Mimi 实例。 "); return }
        let source = sourceRoot.path, python = dataRoot.appendingPathComponent("runtime/bin/python3").path
        let state = dataRoot.appendingPathComponent("state").path, config = dataRoot.appendingPathComponent("config.json").path
        guard FileManager.default.isExecutableFile(atPath: python), FileManager.default.fileExists(atPath: source + "/backend/deploy/mimi_cli/mimi_harness.py") else { message("Mimi runtime is not installed. Run the package setup before opening Mimi. / Mimi 运行时尚未安装，请先运行安装步骤。 "); return }
        do {
            let proc = Process(); proc.executableURL = URL(fileURLWithPath: python); proc.currentDirectoryURL = sourceRoot
            proc.arguments = ["-m", "deploy.mimi_cli.mimi_harness", "start", "--state-root", state, "--frontend-root", source + "/frontend", "--config", config, "--port", "18260"]
            let inherited = ProcessInfo.processInfo.environment
            var env: [String: String] = [:]
            for key in ["PATH", "HOME", "LANG", "LC_ALL", "TZ", "TMPDIR"] { if let value = inherited[key] { env[key] = value } }
            env["PYTHONPATH"] = source + "/backend:" + source + "/backend/core"; proc.environment = env
            let logs = dataRoot.appendingPathComponent("logs", isDirectory: true); try FileManager.default.createDirectory(at: logs, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
            let log = logs.appendingPathComponent("host.log"); if !FileManager.default.fileExists(atPath: log.path) { FileManager.default.createFile(atPath: log.path, contents: nil, attributes: [.posixPermissions: 0o600]) }
            let output = try FileHandle(forWritingTo: log); try output.seekToEnd(); proc.standardOutput = output; proc.standardError = output
            try proc.run(); host = proc; waitForHost(attempt: 0)
        } catch { message("Mimi could not start. Check the local log. / Mimi 启动失败，请查看本地日志。") }
    }
    func portIsFree() -> Bool {
        let fd = socket(AF_INET, SOCK_STREAM, 0); if fd < 0 { return false }; defer { close(fd) }
        var address = sockaddr_in(); address.sin_len = UInt8(MemoryLayout<sockaddr_in>.size); address.sin_family = sa_family_t(AF_INET)
        address.sin_port = in_port_t(18260).bigEndian; address.sin_addr = in_addr(s_addr: in_addr_t(0x7f000001).bigEndian)
        return withUnsafePointer(to: &address) { $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { Darwin.bind(fd, $0, socklen_t(MemoryLayout<sockaddr_in>.size)) == 0 } }
    }
    func waitForHost(attempt: Int) {
        guard host?.isRunning == true else { message("Mimi stopped. Configure Mimi and inspect the local log. / Mimi 已停止，请检查配置和本地日志。"); return }
        if attempt >= 80 { message("Mimi is not ready yet. See the local log. / Mimi 尚未就绪，请查看日志。"); return }
        URLSession.shared.dataTask(with: URL(string: "http://127.0.0.1:18260/api/health")!) { _, response, _ in
            DispatchQueue.main.async {
                guard self.host?.isRunning == true else { self.message("Mimi stopped. See the local log. / Mimi 已停止，请查看日志。"); return }
                if (response as? HTTPURLResponse)?.statusCode == 200 { self.reconnect() }
                else { DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) { self.waitForHost(attempt: attempt + 1) } }
            }
        }.resume()
    }
    func message(_ text: String) { let a = NSAlert(); a.messageText = text; a.beginSheetModal(for: window) }
    @objc func reconnect() { web.load(URLRequest(url: origin, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 15)) }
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
let app = NSApplication.shared
let delegate = App(); app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()
