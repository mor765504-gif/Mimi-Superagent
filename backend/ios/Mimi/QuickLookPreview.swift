// Standalone iOS Quick Look preview helper for Mimi (Track 3 DSH Resource Preview Bridge).
//
// Integration instructions for ios/Mimi/MimiWebView.swift:
// 1. Add `@State private var quickLookURL: URL?` (or bind on Coordinator).
// 2. Register `config.userContentController.add(quickLookBridge, name: "mimiQuickLook")`
// 3. Present `.sheet(item: $quickLookItem) { item in QuickLookPreviewController(url: item.url) { cleanup() } }`

import Foundation
import QuickLook
import SwiftUI
import UIKit
import WebKit

public struct QuickLookPreviewItem: Identifiable {
    public let id = UUID()
    public let url: URL
    public init(url: URL) { self.url = url }
}

public struct QuickLookPreviewController: UIViewControllerRepresentable {
    public let url: URL
    public let onDismiss: (() -> Void)?

    public init(url: URL, onDismiss: (() -> Void)? = nil) {
        self.url = url
        self.onDismiss = onDismiss
    }

    public func makeCoordinator() -> Coordinator {
        Coordinator(url: url, onDismiss: onDismiss)
    }

    public func makeUIViewController(context: Context) -> UINavigationController {
        let ql = QLPreviewController()
        ql.dataSource = context.coordinator
        ql.delegate = context.coordinator
        let nav = UINavigationController(rootViewController: ql)
        return nav
    }

    public func updateUIViewController(_ uiViewController: UINavigationController, context: Context) {}

    public final class Coordinator: NSObject, QLPreviewControllerDataSource, QLPreviewControllerDelegate {
        private let url: URL
        private let onDismiss: (() -> Void)?

        init(url: URL, onDismiss: (() -> Void)?) {
            self.url = url
            self.onDismiss = onDismiss
        }

        public func numberOfPreviewItems(in controller: QLPreviewController) -> Int { 1 }

        public func previewController(_ controller: QLPreviewController, previewItemAt index: Int) -> QLPreviewItem {
            url as NSURL
        }

        public func previewControllerDidDismiss(_ controller: QLPreviewController) {
            onDismiss?()
        }
    }
}

public final class MimiIOSQuickLookBridge: NSObject, WKScriptMessageHandler {
    private let baseURLProvider: () -> URL?
    private let tokenProvider: (() -> String?)?
    private let onPreviewReady: (URL) -> Void

    public init(
        baseURLProvider: @escaping () -> URL?,
        tokenProvider: (() -> String?)? = nil,
        onPreviewReady: @escaping (URL) -> Void
    ) {
        self.baseURLProvider = baseURLProvider
        self.tokenProvider = tokenProvider
        self.onPreviewReady = onPreviewReady
        super.init()
    }

    public func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.name == "mimiQuickLook",
              message.frameInfo.isMainFrame,
              let body = message.body as? [String: Any],
              (body["op"] as? String) == "preview",
              let apiUrlPath = body["url"] as? String,
              apiUrlPath.hasPrefix("/api/"),
              !apiUrlPath.hasPrefix("//"),
              let baseURL = baseURLProvider(),
              let targetURL = URL(string: apiUrlPath, relativeTo: baseURL)?.absoluteURL,
              targetURL.host == baseURL.host,
              targetURL.port == baseURL.port else {
            return
        }

        let rawName = (body["name"] as? String) ?? "preview.bin"
        let leaf = (rawName as NSString).lastPathComponent
            .replacingOccurrences(of: "[^A-Za-z0-9._-]", with: "_", options: .regularExpression)
        let safeName = leaf.isEmpty ? "preview.bin" : String(leaf.prefix(120))

        var request = URLRequest(url: targetURL, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 20)
        if let token = tokenProvider?(), !token.isEmpty {
            request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        }
        URLSession.shared.dataTask(with: request) { [weak self] data, response, _ in
            guard let self = self,
                  let http = response as? HTTPURLResponse,
                  (200...299).contains(http.statusCode),
                  let bytes = data, !bytes.isEmpty else {
                return
            }
            let dir = FileManager.default.temporaryDirectory
                .appendingPathComponent("mimi-ios-ql-\(UUID().uuidString)", isDirectory: true)
            try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            let fileURL = dir.appendingPathComponent(safeName)
            do {
                try bytes.write(to: fileURL, options: [.atomic])
                DispatchQueue.main.async {
                    self.onPreviewReady(fileURL)
                }
            } catch {
                try? FileManager.default.removeItem(at: dir)
            }
        }.resume()
    }
}
