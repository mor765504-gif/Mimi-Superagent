import SwiftUI
#if canImport(UIKit)
import UIKit
#elseif canImport(AppKit)
import AppKit
#endif

private typealias MultiAgentViewState<Value> = SwiftUI.State<Value>

/// Global single-avatar Wanzi motion mutex (Endgame UI-2 discipline):
/// - Default static on initial render.
/// - Triggers ONE gentle vertical nudge (~0.40s) ONLY when real activity state changes, then stops.
/// - Never loops even while tasks are running; never animates multiple Wanzis simultaneously.
/// - Hair / pixel layers untouched.
@MainActor
final class WanziMotionCoordinator: ObservableObject {
    static let shared = WanziMotionCoordinator()

    @Published private(set) var activeNudgeID: String?
    @Published private(set) var nudgeOffset: CGFloat = 0

    private var lastExpressions: [String: WanziExpressionState] = [:]
    private var clearTask: Task<Void, Never>?

    func observe(avatarID: String, expression: WanziExpressionState, reduceMotion: Bool) {
        guard let previous = lastExpressions[avatarID] else {
            lastExpressions[avatarID] = expression
            return
        }
        guard previous != expression else {
            return
        }
        lastExpressions[avatarID] = expression
        guard !reduceMotion, activeNudgeID == nil else {
            return
        }
        activeNudgeID = avatarID
        withAnimation(.easeOut(duration: 0.18)) {
            nudgeOffset = -2.5
        }
        clearTask?.cancel()
        clearTask = Task { @MainActor [weak self] in
            try? await Task.sleep(nanoseconds: 180_000_000)
            guard let self, !Task.isCancelled else { return }
            withAnimation(.easeInOut(duration: 0.22)) {
                self.nudgeOffset = 0
            }
            try? await Task.sleep(nanoseconds: 240_000_000)
            guard !Task.isCancelled else { return }
            if self.activeNudgeID == avatarID {
                self.activeNudgeID = nil
            }
        }
    }

    func resetForTesting() {
        clearTask?.cancel()
        clearTask = nil
        activeNudgeID = nil
        nudgeOffset = 0
        lastExpressions.removeAll()
    }
}

/// Inline multi-agent coordination card rendered inside `NativeChatScreen`.
struct MultiAgentActivityView: View {
    let card: MultiAgentTurnCard

    @Environment(\.colorScheme) private var colorScheme
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.accessibilityReduceTransparency) private var reduceTransparency
    @AppStorage("mimi.nativeChat.palette") private var palette = "purple"
    @AppStorage("mimi.nativeChat.displayMode") private var displayMode = "system"
    @ObservedObject private var wanziMotion = WanziMotionCoordinator.shared
    @MultiAgentViewState private var expandedTaskIDs: Set<String> = []

    private var dark: Bool {
        switch displayMode {
        case "light": return false
        case "dark": return true
        default: return colorScheme == .dark
        }
    }

    private var ink: Color {
        dark ? .white : Color(red: 32 / 255, green: 36 / 255, blue: 44 / 255)
    }

    private var muted: Color {
        dark ? Color(white: 164 / 255) : Color(red: 96 / 255, green: 107 / 255, blue: 120 / 255)
    }

    private var inputSurface: Color {
        dark ? Color(white: 41 / 255) : Color(red: 232 / 255, green: 237 / 255, blue: 241 / 255)
    }

    private var rowSurface: Color {
        dark ? Color.white.opacity(0.06) : Color.black.opacity(0.035)
    }

    private var accent: Color {
        if dark {
            return palette == "blue"
                ? Color(red: 143 / 255, green: 168 / 255, blue: 255 / 255)
                : Color(red: 232 / 255, green: 194 / 255, blue: 230 / 255)
        }
        return palette == "blue"
            ? Color(red: 92 / 255, green: 124 / 255, blue: 246 / 255)
            : Color(red: 114 / 255, green: 36 / 255, blue: 108 / 255)
    }

    private var toggleAnimation: Animation? {
        reduceMotion ? nil : .easeInOut(duration: 0.2)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            headerView

            if let summary = card.summary?.trimmingCharacters(in: .whitespacesAndNewlines), !summary.isEmpty {
                Text(summary)
                    .font(.subheadline)
                    .foregroundStyle(muted)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if !card.tasks.isEmpty {
                VStack(alignment: .leading, spacing: 8) {
                    ForEach(card.tasks) { task in
                        workerRow(task)
                    }
                }
            }

            footerView
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background { glassCardBackground }
        .accessibilityElement(children: .contain)
    }

    private var headerView: some View {
        HStack(spacing: 10) {
            wanziAvatar(id: "header:\(card.id)", for: headerExpression, fallbackSymbol: card.isCompleted ? "checkmark.seal.fill" : "sparkles", size: 28)

            Text(card.title)
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(ink)
                .lineLimit(2)

            Spacer(minLength: 8)

            Text(card.isCompleted ? "已完成" : "协同中")
                .font(.caption2.weight(.semibold))
                .padding(.horizontal, 8)
                .padding(.vertical, 4)
                .foregroundStyle(card.isCompleted ? toneColor(.ok) : accent)
                .background((card.isCompleted ? toneColor(.ok) : accent).opacity(dark ? 0.22 : 0.12), in: Capsule())
        }
    }

    private var headerExpression: WanziExpressionState {
        if card.isCompleted {
            return card.tasks.contains(where: { $0.status == .blocked }) ? .blocked : .done
        }
        if card.tasks.contains(where: { $0.status == .wait_auth }) { return .wait_auth }
        if card.tasks.contains(where: { $0.status == .running }) { return .running }
        if card.tasks.contains(where: { $0.status == .thinking }) { return .thinking }
        return .idle
    }

    private func workerRow(_ task: MultiAgentTaskItem) -> some View {
        let isExpanded = expandedTaskIDs.contains(task.task_id)
        let hasDetails = hasDetailContent(task)
        let badgeColor = toneColor(task.status.tone)

        return VStack(alignment: .leading, spacing: 8) {
            Button {
                guard hasDetails else { return }
                withAnimation(toggleAnimation) {
                    if isExpanded {
                        expandedTaskIDs.remove(task.task_id)
                    } else {
                        expandedTaskIDs.insert(task.task_id)
                    }
                }
            } label: {
                HStack(alignment: .center, spacing: 10) {
                    wanziAvatar(
                        id: "task:\(task.task_id)",
                        for: task.status.wanziExpression,
                        fallbackSymbol: task.status.fallbackSymbolName,
                        size: 32
                    )

                    VStack(alignment: .leading, spacing: 3) {
                        Text(task.displayTitle)
                            .font(.subheadline.weight(.medium))
                            .foregroundStyle(ink)
                            .lineLimit(2)
                            .multilineTextAlignment(.leading)

                        HStack(spacing: 6) {
                            Text("\(task.displayAgentName) · \(task.displayModel)")
                                .font(.caption)
                                .foregroundStyle(muted)
                                .lineLimit(1)

                            if let progress = task.progress?.trimmingCharacters(in: .whitespacesAndNewlines), !progress.isEmpty {
                                Text(progress)
                                    .font(.caption2.monospacedDigit())
                                    .foregroundStyle(muted)
                                    .padding(.horizontal, 5)
                                    .padding(.vertical, 1)
                                    .background(ink.opacity(0.06), in: Capsule())
                            }
                        }
                    }

                    Spacer(minLength: 6)

                    Text(task.status.chineseLabel)
                        .font(.caption2.weight(.semibold))
                        .foregroundStyle(badgeColor)
                        .padding(.horizontal, 8)
                        .padding(.vertical, 4)
                        .background(badgeColor.opacity(dark ? 0.22 : 0.12), in: Capsule())

                    if hasDetails {
                        Image(systemName: isExpanded ? "chevron.up" : "chevron.down")
                            .font(.caption2.weight(.semibold))
                            .foregroundStyle(muted)
                            .accessibilityHidden(true)
                    }
                }
                .contentShape(Rectangle())
            }
            .buttonStyle(.plain)
            .accessibilityLabel("\(task.displayTitle)，\(task.displayAgentName)，\(task.status.chineseLabel)")
            .accessibilityHint(hasDetails ? (isExpanded ? "收起详情" : "展开详情") : "")

            if isExpanded && hasDetails {
                VStack(alignment: .leading, spacing: 4) {
                    if let detail = task.detail?.trimmingCharacters(in: .whitespacesAndNewlines), !detail.isEmpty {
                        Text(detail)
                            .font(.caption)
                            .foregroundStyle(ink.opacity(0.88))
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    HStack(spacing: 10) {
                        Text("任务: \(task.task_id)")
                        if let seat = task.seat_id?.trimmingCharacters(in: .whitespacesAndNewlines), !seat.isEmpty {
                            Text("席位: \(seat)")
                        }
                    }
                    .font(.caption2.monospaced())
                    .foregroundStyle(muted)
                }
                .padding(.leading, 42)
                .padding(.top, 2)
                .transition(reduceMotion ? .identity : .opacity)
            }
        }
        .padding(10)
        .background(rowSurface, in: RoundedRectangle(cornerRadius: 14, style: .continuous))
    }

    private var footerView: some View {
        HStack {
            Text("\(card.total_count) 项任务 · \(card.completed_count) 项已完成")
                .font(.caption)
                .foregroundStyle(muted)
            Spacer()
        }
        .padding(.top, 2)
    }

    private var glassCardBackground: some View {
        let shape = RoundedRectangle(cornerRadius: 20, style: .continuous)
        return ZStack {
            if reduceTransparency {
                shape.fill(inputSurface)
            } else {
                shape.fill(.ultraThinMaterial)
                    .overlay(shape.fill(inputSurface.opacity(0.55)))
            }
            shape.stroke(ink.opacity(0.1), lineWidth: 0.5)
        }
        .shadow(color: .black.opacity(dark ? 0.28 : 0.1), radius: 7, y: 4)
    }

    @ViewBuilder
    private func wanziAvatar(id: String, for expression: WanziExpressionState, fallbackSymbol: String, size: CGFloat) -> some View {
        let assetName = expression.assetName
        let yOffset: CGFloat = wanziMotion.activeNudgeID == id ? wanziMotion.nudgeOffset : 0
        Group {
            if let image = loadWanziAssetImage(named: assetName) {
                image
                    .interpolation(.none)
                    .resizable()
                    .scaledToFit()
                    .frame(width: size, height: size)
                    .accessibilityHidden(true)
            } else {
                Image(systemName: fallbackSymbol)
                    .font(.system(size: size * 0.62, weight: .semibold))
                    .foregroundStyle(toneColor(expression.tone))
                    .frame(width: size, height: size)
                    .accessibilityHidden(true)
            }
        }
        .offset(y: yOffset)
        .onAppear {
            wanziMotion.observe(avatarID: id, expression: expression, reduceMotion: reduceMotion)
        }
        .onChange(of: expression) { newExpression in
            wanziMotion.observe(avatarID: id, expression: newExpression, reduceMotion: reduceMotion)
        }
    }

    private func loadWanziAssetImage(named name: String) -> Image? {
        #if canImport(UIKit)
        if let uiImage = UIImage(named: name) {
            return Image(uiImage: uiImage)
        }
        return nil
        #elseif canImport(AppKit)
        if let url = Bundle.main.url(forResource: name, withExtension: "png"),
           let nsImage = NSImage(contentsOf: url) {
            return Image(nsImage: nsImage)
        }
        if let nsImage = NSImage(named: name) {
            return Image(nsImage: nsImage)
        }
        return nil
        #else
        return nil
        #endif
    }

    private func hasDetailContent(_ task: MultiAgentTaskItem) -> Bool {
        if let detail = task.detail?.trimmingCharacters(in: .whitespacesAndNewlines), !detail.isEmpty {
            return true
        }
        return !task.task_id.isEmpty
    }

    private func toneColor(_ tone: WanziSemanticTone) -> Color {
        switch tone {
        case .ok:
            return Color(red: 36 / 255, green: 148 / 255, blue: 92 / 255)
        case .busy:
            return accent
        case .warning:
            return Color(red: 214 / 255, green: 132 / 255, blue: 22 / 255)
        case .bad:
            return Color(red: 210 / 255, green: 62 / 255, blue: 62 / 255)
        case .rest:
            return muted
        }
    }
}
