// Standalone macOS Quick Look helper for Mimi (Track 3 DSH Resource Preview Bridge).
//
// Integration instructions for mac/Mimi.swift (applied during Track integration):
// 1. Keep `mimiQuickLookHandler = MimiQuickLookBridge(workspaceRootProvider: { ... })` on the WebView coordinator.
// 2. Register on WKUserContentController:
//      config.userContentController.add(mimiQuickLookHandler, name: "mimiQuickLook")
// 3. In `window.__mimiHost`, optionally expose `openQuickLook(payload)` forwarding to `mimiQuickLook`.

import AppKit
import Foundation
import Quartz
import WebKit

public final class MimiQuickLookBridge: NSObject, WKScriptMessageHandler, QLPreviewPanelDataSource, QLPreviewPanelDelegate {
    public typealias WorkspaceRootProvider = (_ sessionId: String) -> URL?

    private let workspaceRootProvider: WorkspaceRootProvider?
    private let allowedPorts: ClosedRange<Int>
    private var currentPreviewURL: URL?
    private var ownedTempFileURL: URL?

    public init(
        allowedPorts: ClosedRange<Int> = 18260...18269,
        workspaceRootProvider: WorkspaceRootProvider? = nil
    ) {
        self.allowedPorts = allowedPorts
        self.workspaceRootProvider = workspaceRootProvider
        super.init()
    }

    deinit {
        cleanupTempFile()
    }

    public func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.name == "mimiQuickLook" else { return }
        guard message.frameInfo.isMainFrame else { return }
        let origin = message.frameInfo.securityOrigin
        let host = origin.host.lowercased()
        guard (host == "127.0.0.1" || host == "localhost"),
              allowedPorts.contains(origin.port) else {
            return
        }
        guard let body = message.body as? [String: Any],
              (body["op"] as? String) == "preview" else {
            return
        }

        let sessionId = (body["session_id"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let relPath = (body["path"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let apiUrlPath = (body["url"] as? String)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let fileName = sanitizeLeafName((body["name"] as? String) ?? "preview")

        if !sessionId.isEmpty,
           !relPath.isEmpty,
           let rootURL = workspaceRootProvider?(sessionId),
           let safeLocal = resolveAuthorizedWorkspaceFile(root: rootURL, relativePath: relPath) {
            DispatchQueue.main.async { [weak self] in
                self?.presentFile(safeLocal, isTemp: false)
            }
            return
        }

        // Only fetch strictly validated same-origin API URLs (never file:// or external origins).
        guard apiUrlPath.hasPrefix("/api/"),
              !apiUrlPath.hasPrefix("//"),
              let targetURL = URL(string: "\(origin.`protocol`)://\(origin.host):\(origin.port)\(apiUrlPath)") else {
            return
        }

        let task = URLSession.shared.dataTask(with: targetURL) { [weak self] data, response, _ in
            guard let self = self,
                  let http = response as? HTTPURLResponse,
                  (200...299).contains(http.statusCode),
                  let bytes = data, !bytes.isEmpty else {
                return
            }
            let stagingDir = FileManager.default.temporaryDirectory
                .appendingPathComponent("mimi-quicklook-\(UUID().uuidString)", isDirectory: true)
            try? FileManager.default.createDirectory(at: stagingDir, withIntermediateDirectories: true)
            let stagedFile = stagingDir.appendingPathComponent(fileName)
            do {
                try bytes.write(to: stagedFile, options: [.atomic])
                try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: stagedFile.path)
                DispatchQueue.main.async {
                    self.presentFile(stagedFile, isTemp: true)
                }
            } catch {
                try? FileManager.default.removeItem(at: stagingDir)
            }
        }
        task.resume()
    }

    public func presentFile(_ fileURL: URL, isTemp: Bool) {
        cleanupTempFile()
        currentPreviewURL = fileURL
        if isTemp {
            ownedTempFileURL = fileURL
        }
        guard let panel = QLPreviewPanel.shared() else { return }
        panel.dataSource = self
        panel.delegate = self
        if panel.isVisible {
            panel.reloadData()
        } else {
            panel.makeKeyAndOrderFront(nil)
        }
    }

    public func numberOfPreviewItems(in panel: QLPreviewPanel!) -> Int {
        currentPreviewURL == nil ? 0 : 1
    }

    public func previewPanel(_ panel: QLPreviewPanel!, previewItemAt index: Int) -> QLPreviewItem! {
        currentPreviewURL as NSURL?
    }

    public func previewPanelDidClose(_ panel: QLPreviewPanel!) {
        currentPreviewURL = nil
        cleanupTempFile()
    }

    /// Strict lexical + symlink containment check matching server MGRS rules.
    public func resolveAuthorizedWorkspaceFile(root: URL, relativePath: String) -> URL? {
        let trimmed = relativePath.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty,
              !trimmed.hasPrefix("/"),
              !trimmed.contains("\0"),
              !trimmed.contains("\\") else {
            return nil
        }
        let segments = trimmed.split(separator: "/").map(String.init)
        guard !segments.isEmpty, !segments.contains(".."), !segments.contains(".") else {
            return nil
        }
        let rootReal = root.resolvingSymlinksInPath().standardizedFileURL
        let candidate = segments.reduce(rootReal) { acc, seg in
            acc.appendingPathComponent(seg, isDirectory: false)
        }
        let resolved = candidate.resolvingSymlinksInPath().standardizedFileURL
        let rootPrefix = rootReal.path.hasSuffix("/") ? rootReal.path : rootReal.path + "/"
        guard resolved.path.hasPrefix(rootPrefix) else {
            return nil
        }
        var isDir: ObjCBool = false
        guard FileManager.default.fileExists(atPath: resolved.path, isDirectory: &isDir), !isDir.boolValue else {
            return nil
        }
        return resolved
    }

    private func sanitizeLeafName(_ raw: String) -> String {
        let leaf = (raw as NSString).lastPathComponent
        let cleaned = leaf.replacingOccurrences(of: "[^A-Za-z0-9._-]", with: "_", options: .regularExpression)
        return cleaned.isEmpty ? "preview.bin" : String(cleaned.prefix(120))
    }

    private func cleanupTempFile() {
        if let tempFile = ownedTempFileURL {
            ownedTempFileURL = nil
            try? FileManager.default.removeItem(at: tempFile.deletingLastPathComponent())
        }
    }
}
