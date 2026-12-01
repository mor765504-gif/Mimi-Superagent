import SwiftUI
import UIKit
import WebKit

struct MimiWebView: UIViewRepresentable {
    @Environment(\.horizontalSizeClass) private var horizontalSizeClass
    @Environment(\.verticalSizeClass) private var verticalSizeClass
    @ObservedObject var session: SessionManager
    @ObservedObject var notifications: NotificationManager
    @Binding var sharePayload: [Any]?
    let pendingDeepLinkURL: URL?

    private static func traitName(_ sizeClass: UserInterfaceSizeClass?) -> String {
        switch sizeClass {
        case .compact: return "compact"
        case .regular: return "regular"
        case .none: return "unspecified"
        @unknown default: return "unspecified"
        }
    }

    private var currentTraitsPayload: (horizontal: String, vertical: String, reduceMotion: Bool, reduceTransparency: Bool, increaseContrast: Bool) {
        (
            Self.traitName(horizontalSizeClass),
            Self.traitName(verticalSizeClass),
            UIAccessibility.isReduceMotionEnabled,
            UIAccessibility.isReduceTransparencyEnabled,
            UIAccessibility.isDarkerSystemColorsEnabled
        )
    }

    func makeCoordinator() -> Coordinator {
        Coordinator(session: session, notifications: notifications) { items in
            sharePayload = items
        }
    }

    func makeUIView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .default()
        config.allowsInlineMediaPlayback = true
        config.userContentController.add(context.coordinator, name: "mimiNotifications")
        config.userContentController.add(context.coordinator, name: "mimiHost")
        config.userContentController.add(context.coordinator.quickLookBridge, name: "mimiQuickLook")

        let initialTraits = currentTraitsPayload
        let bridge = """
        (() => {
          let seq = 0, pending = {};
          window.__mimiNotifyResult = (id, allowed) => {
            if (pending[id]) { pending[id](allowed ? 'granted' : 'denied'); delete pending[id]; }
          };
          class MimiNotification {
            static permission = 'default';
            static requestPermission() {
              return new Promise(resolve => {
                const id = String(++seq);
                pending[id] = value => { MimiNotification.permission = value; resolve(value); };
                window.webkit?.messageHandlers?.mimiNotifications?.postMessage({ op: 'permission', id });
              });
            }
            constructor(title, options = {}) {
              if (MimiNotification.permission === 'granted') {
                window.webkit?.messageHandlers?.mimiNotifications?.postMessage({
                  op: 'show',
                  title: String(title).slice(0, 200),
                  body: String(options.body || '').slice(0, 1000)
                });
              }
            }
          }
          window.Notification = MimiNotification;
          const traits = {
            horizontalSizeClass: '\(initialTraits.horizontal)',
            verticalSizeClass: '\(initialTraits.vertical)',
            reduceMotion: \(initialTraits.reduceMotion ? "true" : "false"),
            reduceTransparency: \(initialTraits.reduceTransparency ? "true" : "false"),
            increaseContrast: \(initialTraits.increaseContrast ? "true" : "false")
          };
          const syncHostTraitClasses = (next) => {
            const root = document.documentElement;
            if (!root) return;
            root.dataset.iosHSizeClass = String(next.horizontalSizeClass || 'unspecified');
            root.dataset.iosVSizeClass = String(next.verticalSizeClass || 'unspecified');
            root.dataset.reduceMotion = next.reduceMotion ? 'true' : 'false';
            root.dataset.reduceTransparency = next.reduceTransparency ? 'true' : 'false';
            root.dataset.increaseContrast = next.increaseContrast ? 'true' : 'false';
          };
          window.__mimiHostTraits = traits;
          window.__mimiUpdateHostTraits = (next) => {
            if (!next || typeof next !== 'object') return;
            Object.assign(traits, next);
            syncHostTraitClasses(traits);
            window.dispatchEvent(new CustomEvent('mimi:host-traits', { detail: { ...traits } }));
          };
          syncHostTraitClasses(traits);
          window.__mimiHost = Object.freeze({
            platform: 'ios-wkwebview',
            contract: 'mimi-ui/1',
            channel: '\(session.channel)',
            get horizontalSizeClass() { return traits.horizontalSizeClass; },
            get verticalSizeClass() { return traits.verticalSizeClass; },
            get reduceMotion() { return traits.reduceMotion; },
            get reduceTransparency() { return traits.reduceTransparency; },
            get increaseContrast() { return traits.increaseContrast; },
            getHostTraits() { return { ...traits }; },
            openCapabilities(preset = '') {
              window.webkit?.messageHandlers?.mimiHost?.postMessage({ op: 'open_capabilities', preset: String(preset || '').slice(0, 16) });
            },
            openManualFallback(url = '') {
              window.webkit?.messageHandlers?.mimiHost?.postMessage({ op: 'manual_fallback', url: String(url || '').slice(0, 256) });
            },
            shareText(text = '') {
              window.webkit?.messageHandlers?.mimiHost?.postMessage({ op: 'share', text: String(text || '').slice(0, 4000) });
            },
            openQuickLook(payload = {}) {
              window.webkit?.messageHandlers?.mimiQuickLook?.postMessage({ op: 'preview', ...(payload && typeof payload === 'object' ? payload : {}) });
            }
          });
        })();
        """
        config.userContentController.addUserScript(
            WKUserScript(source: bridge, injectionTime: .atDocumentStart, forMainFrameOnly: true)
        )

        let webView = WKWebView(frame: .zero, configuration: config)
        webView.navigationDelegate = context.coordinator
        webView.uiDelegate = context.coordinator
        webView.allowsBackForwardNavigationGestures = true
        webView.scrollView.contentInsetAdjustmentBehavior = .automatic
        context.coordinator.webView = webView
        context.coordinator.latestTraits = initialTraits
        loadEntry(in: webView)
        return webView
    }

    func updateUIView(_ webView: WKWebView, context: Context) {
        let traits = currentTraitsPayload
        context.coordinator.latestTraits = traits
        context.coordinator.pushTraits(traits, to: webView)
        if let deepLink = pendingDeepLinkURL {
            context.coordinator.handleMimiScheme(deepLink)
        }
        if let baseURL = session.remoteBaseURL,
           let token = session.sessionToken,
           webView.url?.host?.lowercased() != baseURL.host?.lowercased() {
            injectCookieAndLoad(baseURL: baseURL, token: token, in: webView)
        }
    }

    private func loadEntry(in webView: WKWebView) {
        if let baseURL = session.remoteBaseURL, let token = session.sessionToken {
            injectCookieAndLoad(baseURL: baseURL, token: token, in: webView)
            return
        }
        if let bundledIndex = Bundle.main.url(forResource: "index", withExtension: "html", subdirectory: "WebAssets") {
            webView.loadFileURL(bundledIndex, allowingReadAccessTo: bundledIndex.deletingLastPathComponent())
        }
    }

    private func injectCookieAndLoad(baseURL: URL, token: String, in webView: WKWebView) {
        guard let host = baseURL.host else { return }
        let props: [HTTPCookiePropertyKey: Any] = [
            .domain: host,
            .path: "/",
            .name: "ui26_remote_session",
            .value: token,
            .secure: true,
        ]
        if let cookie = HTTPCookie(properties: props) {
            webView.configuration.websiteDataStore.httpCookieStore.setCookie(cookie) {
                var request = URLRequest(url: baseURL, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 20)
                request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
                webView.load(request)
            }
        }
    }

    @MainActor
    final class Coordinator: NSObject, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler {
        private let session: SessionManager
        private let notifications: NotificationManager
        private let onShare: ([Any]) -> Void
        weak var webView: WKWebView?
        lazy var quickLookBridge = MimiIOSQuickLookBridge(
            baseURLProvider: { [weak self] in self?.session.remoteBaseURL },
            onPreviewReady: { [weak self] url in self?.presentQuickLook(url: url) }
        )
        var latestTraits: (horizontal: String, vertical: String, reduceMotion: Bool, reduceTransparency: Bool, increaseContrast: Bool) = ("unspecified", "unspecified", false, false, false)

        init(session: SessionManager, notifications: NotificationManager, onShare: @escaping ([Any]) -> Void) {
            self.session = session
            self.notifications = notifications
            self.onShare = onShare
            super.init()
            let nc = NotificationCenter.default
            nc.addObserver(self, selector: #selector(accessibilityTraitsDidChange), name: UIAccessibility.reduceMotionStatusDidChangeNotification, object: nil)
            nc.addObserver(self, selector: #selector(accessibilityTraitsDidChange), name: UIAccessibility.reduceTransparencyStatusDidChangeNotification, object: nil)
            nc.addObserver(self, selector: #selector(accessibilityTraitsDidChange), name: UIAccessibility.darkerSystemColorsStatusDidChangeNotification, object: nil)
        }

        @objc private func accessibilityTraitsDidChange() {
            let next = (
                latestTraits.horizontal,
                latestTraits.vertical,
                UIAccessibility.isReduceMotionEnabled,
                UIAccessibility.isReduceTransparencyEnabled,
                UIAccessibility.isDarkerSystemColorsEnabled
            )
            latestTraits = next
            if let webView {
                pushTraits(next, to: webView)
            }
        }

        func pushTraits(_ traits: (horizontal: String, vertical: String, reduceMotion: Bool, reduceTransparency: Bool, increaseContrast: Bool), to webView: WKWebView) {
            let js = "window.__mimiUpdateHostTraits?.({horizontalSizeClass:'\(traits.horizontal)',verticalSizeClass:'\(traits.vertical)',reduceMotion:\(traits.reduceMotion ? "true" : "false"),reduceTransparency:\(traits.reduceTransparency ? "true" : "false"),increaseContrast:\(traits.increaseContrast ? "true" : "false")});"
            webView.evaluateJavaScript(js, completionHandler: nil)
        }

        func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
            pushTraits(latestTraits, to: webView)
        }

        func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
            guard message.frameInfo.isMainFrame else { return }
            let origin = message.frameInfo.securityOrigin
            let originURL = SessionValidation.originURL(protocol: origin.protocol, host: origin.host, port: origin.port)
            let isBundled = origin.protocol == "file"
            let isRemote = SessionValidation.isAuthorizedOrigin(originURL, expectedBase: session.remoteBaseURL)
            guard isBundled || isRemote else { return }
            guard let body = message.body as? [String: String], let op = body["op"] else { return }

            if message.name == "mimiHost" {
                switch op {
                case "open_capabilities":
                    let preset = body["preset"] ?? ""
                    guard ["", "cn", "global"].contains(preset) else { return }
                    let arg = preset.isEmpty ? "undefined" : "\"\(preset)\""
                    webView?.evaluateJavaScript("window.ui26CapabilityCenter?.open?.(\(arg))")
                case "manual_fallback":
                    if let raw = body["url"], let url = URL(string: raw) {
                        handleMimiScheme(url)
                    }
                case "share":
                    if let text = body["text"], !text.isEmpty {
                        DispatchQueue.main.async { self.onShare([text]) }
                    }
                default:
                    break
                }
                return
            }

            if message.name == "mimiNotifications" {
                if op == "permission", let id = body["id"], id.allSatisfy({ $0.isNumber }), id.count < 12 {
                    Task { @MainActor in
                        let allowed = await notifications.requestPermission()
                        webView?.evaluateJavaScript("window.__mimiNotifyResult(\"\(id)\", \(allowed ? "true" : "false"))", completionHandler: nil)
                    }
                } else if op == "show", let title = body["title"], let text = body["body"] {
                    Task { @MainActor in
                        await notifications.scheduleLocalNotification(title: title, body: text)
                    }
                }
            }
        }

        private func presentQuickLook(url: URL) {
            var hostVC = webView?.window?.rootViewController
            while let next = hostVC?.presentedViewController {
                hostVC = next
            }
            guard let presenter = hostVC else {
                try? FileManager.default.removeItem(at: url.deletingLastPathComponent())
                return
            }
            let controller = UIHostingController(
                rootView: QuickLookPreviewController(url: url) {
                    try? FileManager.default.removeItem(at: url.deletingLastPathComponent())
                }
            )
            presenter.present(controller, animated: true)
        }

        func handleMimiScheme(_ url: URL) {
            guard url.scheme?.lowercased() == "mimi",
                  url.host?.lowercased() == "settings",
                  url.user == nil, url.password == nil, url.query == nil, url.fragment == nil else {
                return
            }
            let path = url.path
            if path == "/migration" {
                webView?.evaluateJavaScript("window.ui26?.activate?.('preferences')")
                return
            }
            guard path == "/capabilities" || path == "/plugins" || path.hasPrefix("/connections/") else {
                return
            }
            webView?.evaluateJavaScript("window.ui26CapabilityCenter?.open?.()")
        }

        func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction, decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
            guard let url = action.request.url else {
                decisionHandler(.cancel)
                return
            }
            if url.isFileURL {
                decisionHandler(.allow)
                return
            }
            if SessionValidation.isAuthorizedOrigin(url, expectedBase: session.remoteBaseURL) {
                decisionHandler(.allow)
                return
            }
            if url.scheme?.lowercased() == "mimi" {
                handleMimiScheme(url)
                decisionHandler(.cancel)
                return
            }
            if action.navigationType == .linkActivated && ["http", "https"].contains(url.scheme?.lowercased() ?? "") {
                UIApplication.shared.open(url)
                decisionHandler(.cancel)
                return
            }
            decisionHandler(.cancel)
        }
    }
}
