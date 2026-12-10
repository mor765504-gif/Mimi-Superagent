import SwiftUI
import UIKit
import WebKit

private final class MimiLocalAssetSchemeHandler: NSObject, WKURLSchemeHandler {
    static let scheme = "mimi-app"
    static let entryURL = URL(string: "mimi-app://local/index.html")!

    private let assetsRoot: URL?

    override init() {
        self.assetsRoot = Bundle.main.url(forResource: "WebAssets", withExtension: nil)?.standardizedFileURL
        super.init()
    }

    private static func mimeType(for pathExtension: String) -> String {
        switch pathExtension.lowercased() {
        case "html", "htm": return "text/html; charset=utf-8"
        case "css": return "text/css; charset=utf-8"
        case "js", "mjs": return "application/javascript; charset=utf-8"
        case "json", "map": return "application/json; charset=utf-8"
        case "svg": return "image/svg+xml"
        case "png": return "image/png"
        case "jpg", "jpeg": return "image/jpeg"
        case "webp": return "image/webp"
        case "gif": return "image/gif"
        case "woff2": return "font/woff2"
        case "woff": return "font/woff"
        case "ttf": return "font/ttf"
        case "otf": return "font/otf"
        default: return "application/octet-stream"
        }
    }

    func webView(_ webView: WKWebView, start urlSchemeTask: WKURLSchemeTask) {
        guard let root = assetsRoot,
              let url = urlSchemeTask.request.url else {
            urlSchemeTask.didFailWithError(URLError(.fileDoesNotExist))
            return
        }
        var relPath = url.path
        while relPath.hasPrefix("/") { relPath.removeFirst() }
        if relPath.isEmpty { relPath = "index.html" }

        let candidate = root.appendingPathComponent(relPath).standardizedFileURL
        let rootPrefix = root.path.hasSuffix("/") ? root.path : root.path + "/"
        guard candidate.path.hasPrefix(rootPrefix),
              let data = try? Data(contentsOf: candidate) else {
            let response = HTTPURLResponse(
                url: url, statusCode: 404, httpVersion: "HTTP/1.1",
                headerFields: ["Content-Type": "text/plain; charset=utf-8"]
            )!
            urlSchemeTask.didReceive(response)
            urlSchemeTask.didReceive(Data("Not Found".utf8))
            urlSchemeTask.didFinish()
            return
        }
        let response = HTTPURLResponse(
            url: url, statusCode: 200, httpVersion: "HTTP/1.1",
            headerFields: [
                "Content-Type": Self.mimeType(for: candidate.pathExtension),
                "Content-Length": "\(data.count)",
                "Cache-Control": "no-cache",
            ]
        )!
        urlSchemeTask.didReceive(response)
        urlSchemeTask.didReceive(data)
        urlSchemeTask.didFinish()
    }

    func webView(_ webView: WKWebView, stop urlSchemeTask: WKURLSchemeTask) {}
}

struct MimiWebView: UIViewRepresentable {
    @Environment(\.horizontalSizeClass) private var horizontalSizeClass
    @Environment(\.verticalSizeClass) private var verticalSizeClass
    @ObservedObject var session: SessionManager
    @ObservedObject var notifications: NotificationManager
    @Binding var sharePayload: [Any]?
    let pendingDeepLinkURL: URL?
    let conversationID: String?
    var workspaceDestination: MimiWorkspaceDestination? = nil
    @ObservedObject var paymentHandoffBridge: PaymentHandoffBridge
    let registerForPush: () -> Void
    let onPaymentReturn: (URL) -> Void
    var onCloseWorkspace: (() -> Void)? = nil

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
        Coordinator(
            session: session, notifications: notifications,
            paymentHandoffBridge: paymentHandoffBridge, registerForPush: registerForPush,
            onPaymentReturn: onPaymentReturn, onShare: { items in sharePayload = items },
            onCloseWorkspace: onCloseWorkspace
        )
    }

    func makeUIView(context: Context) -> WKWebView {
        let config = WKWebViewConfiguration()
        config.websiteDataStore = .default()
        config.allowsInlineMediaPlayback = true
        config.setURLSchemeHandler(MimiLocalAssetSchemeHandler(), forURLScheme: MimiLocalAssetSchemeHandler.scheme)
        config.userContentController.add(context.coordinator, name: "mimiNotifications")
        config.userContentController.add(context.coordinator, name: "mimiHost")
        config.userContentController.add(context.coordinator.quickLookBridge, name: "mimiQuickLook")
        config.userContentController.add(context.coordinator.appleEcosystemBridge, name: AppleEcosystemBridge.messageHandlerName)

        let initialTraits = currentTraitsPayload
        let bridge = """
        (() => {
          let seq = 0, pending = {}, ecoSeq = 0;
          window.__mimiNotifyResult = (id, allowed) => {
            if (pending[id]) { pending[id](allowed ? 'granted' : 'denied'); delete pending[id]; }
          };
          window.__mimiAppleMapsPending = window.__mimiAppleMapsPending || {};
          window.__mimiAppleEcosystemPending = window.__mimiAppleEcosystemPending || {};
          const resolveEcoPending = (map, id, payload) => {
            const key = String(id || '');
            const entry = map[key];
            if (!entry) return;
            delete map[key];
            if (entry.timer) clearTimeout(entry.timer);
            entry.resolve(payload && typeof payload === 'object' ? payload : { ok: false, error: 'invalid_payload' });
          };
          window.__mimiAppleMapsResolve = (id, payload) => {
            resolveEcoPending(window.__mimiAppleMapsPending, id, payload);
            resolveEcoPending(window.__mimiAppleEcosystemPending, id, payload);
          };
          window.__mimiAppleEcosystemCallback = (id, payload) => {
            resolveEcoPending(window.__mimiAppleEcosystemPending, id, payload);
            resolveEcoPending(window.__mimiAppleMapsPending, id, payload);
          };
          const postEcosystem = (op, payload = {}) => {
            const handler = window.webkit?.messageHandlers?.mimiAppleEcosystem;
            if (!handler) {
              return Promise.resolve({ ok: false, error: 'apple_ecosystem_bridge_unavailable' });
            }
            return new Promise((resolve) => {
              const requestId = 'eco_' + String(++ecoSeq);
              const timer = setTimeout(() => {
                delete window.__mimiAppleEcosystemPending[requestId];
                delete window.__mimiAppleMapsPending[requestId];
                resolve({ ok: false, error: 'timeout' });
              }, 15000);
              const entry = { resolve, timer };
              window.__mimiAppleEcosystemPending[requestId] = entry;
              if (op === 'maps_snapshot' || op === 'maps_search' || op === 'maps_route') {
                window.__mimiAppleMapsPending[requestId] = entry;
              }
              try {
                const safePayload = (payload && typeof payload === 'object') ? payload : {};
                handler.postMessage({ ...safePayload, op, requestId });
              } catch (err) {
                delete window.__mimiAppleEcosystemPending[requestId];
                delete window.__mimiAppleMapsPending[requestId];
                clearTimeout(timer);
                resolve({ ok: false, error: String(err && err.message ? err.message : err) });
              }
            });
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
          const applyMimiShellDataset = () => {
            if (!document.documentElement) return;
            document.documentElement.dataset.mimiPlatform = 'ios-client';
            document.documentElement.dataset.mimiShell = 'mobile';
            document.documentElement.dataset.mimiWorkspace = 'unified';
          };
          applyMimiShellDataset();
          document.addEventListener('DOMContentLoaded', applyMimiShellDataset, { once: true });
          const syncHostTraitClasses = (next) => {
            const root = document.documentElement;
            if (!root) return;
            applyMimiShellDataset();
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
            appleMapsAvailable: true,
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
            },
            appleMapsSnapshot(opts = {}) {
              return postEcosystem('maps_snapshot', opts);
            },
            appleMapsSearch(opts = {}) {
              return postEcosystem('maps_search', opts);
            },
            appleMapsRoute(opts = {}) {
              return postEcosystem('maps_route', opts);
            },
            appleEcosystemCapabilities() {
              return postEcosystem('capabilities', {});
            },
            appleSetConsent(capability, granted) {
              return postEcosystem('setConsent', { capability: String(capability || ''), granted: Boolean(granted) });
            },
            appleLocalAuth(opts = {}) {
              return postEcosystem('local_auth', opts);
            },
            paymentHandoff(opts = {}) {
              const safeOpts = (opts && typeof opts === 'object') ? opts : {};
              window.webkit?.messageHandlers?.mimiHost?.postMessage({ ...safeOpts, op: 'payment_handoff' });
            },
            closeWorkspace() {
              window.webkit?.messageHandlers?.mimiHost?.postMessage({ op: 'close_workspace' });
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
        webView.isOpaque = false
        webView.backgroundColor = .clear
        webView.scrollView.backgroundColor = .clear
        webView.scrollView.contentInsetAdjustmentBehavior = .automatic
        context.coordinator.webView = webView
        context.coordinator.appleEcosystemBridge.webView = webView
        context.coordinator.appleEcosystemBridge.originAuthorizer = { [weak coordinator = context.coordinator] frameInfo in
            coordinator?.isAuthorizedFrame(frameInfo) ?? false
        }
        context.coordinator.latestTraits = initialTraits
        context.coordinator.conversationID = conversationID
        context.coordinator.pendingDeepLink = pendingDeepLinkURL
        context.coordinator.workspaceDestination = workspaceDestination
        context.coordinator.onCloseWorkspace = onCloseWorkspace
        context.coordinator.loadEntryIfNeeded(in: webView)
        return webView
    }

    func updateUIView(_ webView: WKWebView, context: Context) {
        let traits = currentTraitsPayload
        context.coordinator.latestTraits = traits
        context.coordinator.pushTraits(traits, to: webView)
        let coordinator = context.coordinator
        coordinator.conversationID = conversationID
        coordinator.pendingDeepLink = pendingDeepLinkURL
        coordinator.workspaceDestination = workspaceDestination
        coordinator.onCloseWorkspace = onCloseWorkspace
        coordinator.loadEntryIfNeeded(in: webView)
        coordinator.applyWorkspaceIntent()
        coordinator.deliverLatestPaymentReturn()
    }

    @MainActor
    final class Coordinator: NSObject, WKNavigationDelegate, WKUIDelegate, WKScriptMessageHandler {
        private let session: SessionManager
        private let notifications: NotificationManager
        private let registerForPush: () -> Void
        private let onPaymentReturn: (URL) -> Void
        private let onShare: ([Any]) -> Void
        var onCloseWorkspace: (() -> Void)?
        private var loadedConnection: Connection?
        private var finishedLoading = false
        private var openedConversation: String?
        private var handledDeepLink: URL?
        private var appliedDestination: MimiWorkspaceDestination?
        private var deliveredPaymentReturn: PaymentHandoffReturnEvent?
        var conversationID: String?
        var pendingDeepLink: URL?
        var workspaceDestination: MimiWorkspaceDestination?

        private struct Connection: Equatable {
            let baseURL: URL?
            let token: String?
        }

        weak var webView: WKWebView?
        lazy var appleEcosystemBridge = AppleEcosystemBridge()
        private let paymentHandoffBridge: PaymentHandoffBridge
        lazy var quickLookBridge = MimiIOSQuickLookBridge(
            baseURLProvider: { [weak self] in self?.session.remoteBaseURL },
            tokenProvider: { [weak self] in self?.session.sessionToken },
            onPreviewReady: { [weak self] url in self?.presentQuickLook(url: url) }
        )
        var latestTraits: (horizontal: String, vertical: String, reduceMotion: Bool, reduceTransparency: Bool, increaseContrast: Bool) = ("unspecified", "unspecified", false, false, false)

        init(
            session: SessionManager,
            notifications: NotificationManager,
            paymentHandoffBridge: PaymentHandoffBridge,
            registerForPush: @escaping () -> Void,
            onPaymentReturn: @escaping (URL) -> Void,
            onShare: @escaping ([Any]) -> Void,
            onCloseWorkspace: (() -> Void)?
        ) {
            self.session = session
            self.notifications = notifications
            self.paymentHandoffBridge = paymentHandoffBridge
            self.registerForPush = registerForPush
            self.onPaymentReturn = onPaymentReturn
            self.onShare = onShare
            self.onCloseWorkspace = onCloseWorkspace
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

        func loadEntryIfNeeded(in webView: WKWebView) {
            let connection = Connection(baseURL: session.remoteBaseURL, token: session.sessionToken)
            guard loadedConnection != connection else { return }
            loadedConnection = connection
            finishedLoading = false
            openedConversation = nil
            handledDeepLink = nil
            appliedDestination = nil
            webView.stopLoading()
            if let baseURL = connection.baseURL, let token = connection.token, let host = baseURL.host,
               let cookie = HTTPCookie(properties: [
                   .domain: host, .path: "/", .name: "ui26_remote_session", .value: token, .secure: true,
               ]) {
                webView.configuration.websiteDataStore.httpCookieStore.setCookie(cookie) { [weak self, weak webView] in
                    guard self?.loadedConnection == connection else { return }
                    var request = URLRequest(url: baseURL, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 20)
                    request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
                    webView?.load(request)
                }
            } else if Bundle.main.url(forResource: "index", withExtension: "html", subdirectory: "WebAssets") != nil {
                webView.load(URLRequest(url: MimiLocalAssetSchemeHandler.entryURL))
            }
        }

        func webView(_ webView: WKWebView, didStartProvisionalNavigation navigation: WKNavigation!) {
            finishedLoading = false
        }

        func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
            finishedLoading = true
            webView.evaluateJavaScript(
                """
                if (document.documentElement) {
                  document.documentElement.dataset.mimiPlatform = 'ios-client';
                  document.documentElement.dataset.mimiShell = 'mobile';
                  document.documentElement.dataset.mimiWorkspace = 'unified';
                }
                """,
                completionHandler: nil
            )
            pushTraits(latestTraits, to: webView)
            applyWorkspaceIntent()
            deliverLatestPaymentReturn()
        }

        private func isAuthorizedWorkspaceURL(_ url: URL?) -> Bool {
            guard let url else { return false }
            return url.isFileURL
                || url.scheme?.lowercased() == MimiLocalAssetSchemeHandler.scheme
                || SessionValidation.isAuthorizedOrigin(url, expectedBase: session.remoteBaseURL)
        }

        func applyWorkspaceIntent() {
            guard finishedLoading, let webView else { return }
            if let link = pendingDeepLink, link != handledDeepLink, isAuthorizedWorkspaceURL(webView.url) {
                handledDeepLink = link
                handleMimiScheme(link)
                return
            }
            if let destination = workspaceDestination, destination != appliedDestination, destination != .chat,
               isAuthorizedWorkspaceURL(webView.url) {
                appliedDestination = destination
                webView.callAsyncJavaScript(
                    """
                    for (let attempt = 0; attempt < 100 && !window.ui26?.ready; attempt++) {
                      await new Promise(resolve => setTimeout(resolve, 100));
                    }
                    if (!window.ui26?.ready) throw new Error('Workspace unavailable');
                    if (target === 'workshop') {
                      window.ui26CapabilityCenter?.close?.();
                      if (window.ui26.ctx?.dispatch) {
                        await window.ui26.ctx.dispatch('view', { id: 'c0' });
                      } else {
                        window.ui26.ctx?.prototype?.call?.('go', 'c0');
                      }
                    } else if (target === 'library') {
                      window.ui26CapabilityCenter?.close?.();
                      if (window.ui26.ctx?.dispatch) {
                        await window.ui26.ctx.dispatch('view', { id: 'a2' });
                      } else {
                        window.ui26.ctx?.prototype?.call?.('go', 'a2');
                      }
                    } else if (target === 'capabilities') {
                      if (window.ui26CapabilityCenter?.open) {
                        window.ui26CapabilityCenter.open();
                      } else {
                        document.dispatchEvent(new CustomEvent('mimi:open-capabilities'));
                      }
                    } else if (target === 'agentCreator') {
                      document.dispatchEvent(new CustomEvent('mimi:open-agent-creator'));
                    }
                    """,
                    arguments: ["target": destination.rawValue], in: nil, in: .page
                ) { [weak self] result in
                    if case .failure = result, self?.appliedDestination == destination {
                        self?.appliedDestination = nil
                    }
                }
                return
            }
            if let id = conversationID, id != openedConversation, session.isAuthenticated,
               SessionValidation.isAuthorizedOrigin(webView.url, expectedBase: session.remoteBaseURL) {
                openedConversation = id
                appliedDestination = workspaceDestination
                webView.callAsyncJavaScript(
                    """
                    for (let attempt = 0; attempt < 100 && !window.ui26?.ready; attempt++) {
                      await new Promise(resolve => setTimeout(resolve, 100));
                    }
                    if (!window.ui26?.ready) throw new Error('Workspace unavailable');
                    await window.ui26.ctx.dispatch('chat:open', { session_id: conversationID });
                    """,
                    arguments: ["conversationID": id], in: nil, in: .page
                ) { [weak self] result in
                    if case .failure = result, self?.openedConversation == id {
                        self?.openedConversation = nil
                    }
                }
            }
        }

        func deliverLatestPaymentReturn() {
            guard finishedLoading, session.isAuthenticated,
                  SessionValidation.isAuthorizedOrigin(webView?.url, expectedBase: session.remoteBaseURL),
                  let event = paymentHandoffBridge.returnEvent(for: session),
                  event != deliveredPaymentReturn else { return }
            deliveredPaymentReturn = event
            dispatchHostEvent("mimi:payment-handoff-return", detail: [
                "ok": true,
                "handoff_id": event.handoffId,
                "order_id": event.orderId,
                "state": event.state.rawValue,
                "requires_merchant_readback": event.requiresMerchantReadback,
                "can_claim_paid": event.canClaimPaid,
                "callback_paid_claim_ignored": event.callbackPaidClaimIgnored,
            ])
        }

        func isAuthorizedFrame(_ frameInfo: WKFrameInfo) -> Bool {
            guard frameInfo.isMainFrame else { return false }
            let origin = frameInfo.securityOrigin
            let originURL = SessionValidation.originURL(protocol: origin.protocol, host: origin.host, port: origin.port)
            let isBundled = origin.protocol == "file" || origin.protocol == MimiLocalAssetSchemeHandler.scheme
            let isRemote = SessionValidation.isAuthorizedOrigin(originURL, expectedBase: session.remoteBaseURL)
            return isBundled || isRemote
        }

        func userContentController(_ controller: WKUserContentController, didReceive message: WKScriptMessage) {
            guard isAuthorizedFrame(message.frameInfo) else { return }
            guard let body = message.body as? [String: Any], let op = body["op"] as? String else { return }

            if message.name == "mimiHost" {
                switch op {
                case "open_capabilities":
                    let preset = (body["preset"] as? String) ?? ""
                    guard ["", "cn", "global"].contains(preset) else { return }
                    let arg = preset.isEmpty ? "undefined" : "\"\(preset)\""
                    webView?.evaluateJavaScript("window.ui26CapabilityCenter?.open?.(\(arg))")
                case "manual_fallback":
                    if let raw = body["url"] as? String, let url = URL(string: raw) {
                        handleMimiScheme(url)
                    }
                case "share":
                    if let text = body["text"] as? String, !text.isEmpty {
                        DispatchQueue.main.async { self.onShare([text]) }
                    }
                case "payment_handoff":
                    handlePaymentHandoff(body)
                case "close_workspace":
                    DispatchQueue.main.async { self.onCloseWorkspace?() }
                default:
                    break
                }
                return
            }

            if message.name == "mimiNotifications" {
                if op == "permission", let id = body["id"] as? String, id.allSatisfy({ $0.isNumber }), id.count < 12 {
                    Task { @MainActor in
                        let allowed = await notifications.requestPermission()
                        if allowed { registerForPush() }
                        webView?.evaluateJavaScript("window.__mimiNotifyResult(\"\(id)\", \(allowed ? "true" : "false"))", completionHandler: nil)
                    }
                } else if op == "show", let title = body["title"] as? String, let text = body["body"] as? String {
                    Task { @MainActor in
                        await notifications.scheduleLocalNotification(title: title, body: text)
                    }
                }
            }
        }

        private func dispatchHostEvent(_ eventName: String, detail: [String: Any]) {
            guard session.isAuthenticated,
                  SessionValidation.isAuthorizedOrigin(webView?.url, expectedBase: session.remoteBaseURL),
                  JSONSerialization.isValidJSONObject(detail),
                  let data = try? JSONSerialization.data(withJSONObject: detail, options: []),
                  let json = String(data: data, encoding: .utf8) else {
                return
            }
            let js = "window.dispatchEvent(new CustomEvent('\(eventName)', { detail: \(json) }));"
            webView?.evaluateJavaScript(js, completionHandler: nil)
        }

        private func handlePaymentHandoff(_ body: [String: Any]) {
            let handoffId = (body["handoff_id"] as? String) ?? (body["handoffId"] as? String) ?? ""
            let orderId = (body["order_id"] as? String) ?? (body["orderId"] as? String) ?? ""
            let nonce = (body["nonce"] as? String) ?? ""
            let authContextHash = (body["auth_context_hash"] as? String) ?? (body["authContextHash"] as? String) ?? ""
            let pairedDeviceId = (body["paired_device_id"] as? String) ?? (body["pairedDeviceId"] as? String) ?? ""
            let merchantOrigin = (body["merchant_origin"] as? String) ?? (body["merchantOrigin"] as? String) ?? ""
            let rawTarget = (body["target_url"] as? String) ?? (body["targetUrl"] as? String) ?? (body["url"] as? String) ?? ""
            let rawUniversal = (body["universal_link_url"] as? String) ?? (body["universalLinkUrl"] as? String)
            let rawFallback = (body["fallback_cashier_url"] as? String) ?? (body["fallbackCashierUrl"] as? String) ?? rawTarget
            let rawQR = (body["raw_merchant_qr_payload"] as? String) ?? (body["rawMerchantQRPayload"] as? String)
            let kind = HandoffKind(rawValue: (body["handoff_kind"] as? String) ?? (body["handoffKind"] as? String) ?? "payment") ?? .payment
            let channel = (body["channel"] as? String).flatMap { HandoffChannel(rawValue: $0) }
            let authType = ((body["auth_type"] as? String) ?? (body["authType"] as? String)).flatMap { HandoffAuthType(rawValue: $0) }
            let userApproved = (body["user_approved"] as? Bool) ?? (body["userApproved"] as? Bool) ?? false

            guard let targetURL = URL(string: rawTarget),
                  let fallbackURL = URL(string: rawFallback),
                  !merchantOrigin.isEmpty,
                  !handoffId.isEmpty,
                  !orderId.isEmpty,
                  !nonce.isEmpty else {
                dispatchHostEvent("mimi:payment-handoff", detail: [
                    "ok": false,
                    "launched": false,
                    "state": HandoffState.fallbackManualTakeover.rawValue,
                    "reason_code": "INVALID_OR_INCOMPLETE_HANDOFF_REQUEST",
                    "fallback_cashier_url": rawFallback,
                    "raw_merchant_qr_payload": rawQR ?? "",
                    "can_claim_paid": false,
                ])
                return
            }

            let request = PaymentHandoffDispatchRequest(
                handoffId: handoffId,
                orderId: orderId,
                nonce: nonce,
                authContextHash: authContextHash,
                pairedDeviceId: pairedDeviceId,
                merchantOrigin: merchantOrigin,
                targetURL: targetURL,
                universalLinkURL: rawUniversal.flatMap { URL(string: $0) },
                fallbackCashierURL: fallbackURL,
                rawMerchantQRPayload: rawQR,
                handoffKind: kind,
                channel: channel,
                authType: authType,
                userApproved: userApproved
            )
            Task { @MainActor [weak self] in
                guard let self = self else { return }
                do {
                    let outcome = try await self.paymentHandoffBridge.launchHandoff(request, session: self.session)
                    self.dispatchHostEvent("mimi:payment-handoff", detail: [
                        "ok": true,
                        "launched": outcome.launched,
                        "state": outcome.state.rawValue,
                        "reason_code": outcome.reasonCode,
                        "fallback_cashier_url": outcome.fallbackCashierURL.absoluteString,
                        "raw_merchant_qr_payload": outcome.rawMerchantQRPayload ?? "",
                        "can_claim_paid": false,
                    ])
                } catch {
                    self.dispatchHostEvent("mimi:payment-handoff", detail: [
                        "ok": false,
                        "launched": false,
                        "state": HandoffState.fallbackManualTakeover.rawValue,
                        "reason_code": "HANDOFF_LAUNCH_BLOCKED_OR_FAILED",
                        "fallback_cashier_url": request.fallbackCashierURL.absoluteString,
                        "raw_merchant_qr_payload": request.rawMerchantQRPayload ?? "",
                        "can_claim_paid": false,
                        "error": String(describing: error),
                    ])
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
            guard url.scheme?.lowercased() == "mimi" else { return }
            let host = url.host?.lowercased() ?? ""
            let path = url.path
            if host == "payment-handoff", path == "/return" {
                onPaymentReturn(url)
                return
            }
            guard host == "settings",
                  url.user == nil, url.password == nil, url.query == nil, url.fragment == nil else {
                return
            }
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
            if url.isFileURL || url.scheme?.lowercased() == MimiLocalAssetSchemeHandler.scheme {
                decisionHandler(.allow)
                return
            }
            if SessionValidation.isAuthorizedOrigin(url, expectedBase: session.remoteBaseURL) {
                decisionHandler(.allow)
                return
            }
            if url.scheme?.lowercased() == "mimi" {
                if action.navigationType == .linkActivated, isAuthorizedFrame(action.sourceFrame) {
                    handleMimiScheme(url)
                }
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
