import AppKit
import SwiftUI
import WMKit

/// The status of a tool as a symbol: never by colour alone.
struct ToolStatusIcon: View {
    let status: ToolStatus

    var body: some View {
        Image(systemName: symbol)
            .font(.title3)
            .foregroundStyle(style)
            .frame(width: 22)
            .accessibilityLabel(label)
    }

    private var symbol: String {
        switch status {
        case .found: "checkmark.circle.fill"
        case .missingRequired: "xmark.circle.fill"
        case .missingOptional: "minus.circle"
        }
    }

    private var style: AnyShapeStyle {
        switch status {
        case .found: AnyShapeStyle(.green)
        case .missingRequired: AnyShapeStyle(.red)
        case .missingOptional: AnyShapeStyle(.secondary)
        }
    }

    private var label: String {
        switch status {
        case .found: "Found"
        case .missingRequired: "Not found, required"
        case .missingOptional: "Not found, optional"
        }
    }
}

/// A tool of Settings > Tools with its state, its buttons and, while it runs or after, its
/// progress in place.
struct ToolRowView: View {
    let tool: ToolRow
    @Binding var copied: String?
    let press: (ToolRow, ToolAction) -> Void
    let copy: (String, String) -> Void
    /// Shown after the row's buttons: the Agents tab's on/off switch.
    var accessory: AnyView?
    /// An agent's page header: no copy lines, and the path is in its About.
    var isPageHeader = false

    @Environment(ToolsStore.self) private var tools
    @Environment(ActionRunner.self) private var runner
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @State private var showsOutput = false

    var body: some View {
        // The tool's newest run, though its actions change once it ran: Install becomes Update.
        let key = runner.latestKey(tool: tool.id)
        let progress = tools.progress(for: tool.id, runner: runner)
        let state = ToolRowDisplay.state(tool, progress: progress, versionBefore: tools.versionBeforeRun[tool.id])
        VStack(alignment: .leading, spacing: 8) {
            HStack(alignment: .firstTextBaseline, spacing: 10) {
                leading(state)
                VStack(alignment: .leading, spacing: 2) {
                    HStack(spacing: 6) {
                        Text(tool.name)
                        if let version = tool.version {
                            Text(version)
                                .foregroundStyle(.secondary)
                        }
                    }
                    .help(identity)
                    secondLine(state, progress)
                }
                Spacer(minLength: 12)
                trailing(state, key: key, progress: progress)
                if let accessory { accessory }
            }
            if showsOutput, let progress, !progress.isRunning {
                ToolOutputDisclosure(lines: progress.transcript)
                    .padding(.leading, 32)
            }
            ForEach(!isPageHeader ? tool.actions.filter { $0.kind.value == .copy } : [], id: \.id) { action in
                copyLine(action)
                    .padding(.leading, 32)
            }
            if tool.id == "cswap" {
                CswapCheckStatus()
                    .padding(.leading, 32)
            }
        }
        .onChange(of: progress?.startedAt) { showsOutput = false }
        .accessibilityElement(children: .contain)
    }

    // MARK: Lines

    @ViewBuilder
    private func leading(_ state: ToolRowState) -> some View {
        if case .running = state {
            ProgressView()
                .controlSize(.small)
                .frame(width: 22)
        } else {
            ToolStatusIcon(status: ToolRowDisplay.status(tool))
        }
    }

    @ViewBuilder
    private func secondLine(_ state: ToolRowState, _ progress: RunProgress?) -> some View {
        switch state {
        case .upToDate, .unchecked:
            if !isPageHeader, let path = tool.path {
                Text(path)
                    .font(.callout)
                    .foregroundStyle(.secondary)
                    .truncationMode(.middle)
                    .lineLimit(1)
                    .help(path)
            }
        case .updateAvailable(let line, let accessibility):
            Text(line)
                .font(.callout)
                .foregroundStyle(.secondary)
                .accessibilityLabel(accessibility)
        case .checkFailed(let help):
            Text("Could not check for updates")
                .font(.callout)
                .foregroundStyle(.secondary)
                .help(help ?? "")
        case .notInstalled(let line):
            Text(line)
                .font(.callout)
                .foregroundStyle(.secondary)
        case .running(let verb, let line, let isOutput):
            VStack(alignment: .leading, spacing: 2) {
                if let progress {
                    TimelineView(.periodic(from: progress.startedAt, by: 1)) { context in
                        let elapsed = progress.elapsed(now: context.date)
                        Text("\(verb) - \(elapsed.formatted(.time(pattern: .minuteSecond)))")
                            .monospacedDigit()
                            .accessibilityLabel(
                                "\(verb) for "
                                    + elapsed.formatted(.units(allowed: [.hours, .minutes, .seconds], width: .wide))
                            )
                    }
                }
                Text(line)
                    .font(isOutput ? .callout.monospaced() : .callout)
                    .lineLimit(1)
                    .truncationMode(.tail)
                    .help(line)
            }
            .font(.callout)
            .foregroundStyle(.secondary)
            .accessibilityElement(children: .contain)
            .accessibilityLabel(progress?.title ?? "")
        case .finished(let line, let end):
            (Text(Image(systemName: endSymbol(end))).foregroundStyle(endTint(end)) + Text(" " + line))
                .font(.callout)
                .foregroundStyle(.secondary)
                .textSelection(.enabled)
                .lineLimit(3)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityLabel(line)
        }
    }

    private func endSymbol(_ end: RunEnd) -> String {
        switch end {
        case .done: "checkmark.circle.fill"
        case .failed: "xmark.circle.fill"
        case .stopped: "stop.circle.fill"
        case .refused: "exclamationmark.circle.fill"
        }
    }

    private func endTint(_ end: RunEnd) -> Color {
        switch end {
        case .done: .green
        case .failed: .red
        case .stopped, .refused: .secondary
        }
    }

    /// The path and who installed it, for the hover on the name.
    private var identity: String {
        [tool.path, tool.managedBy.flatMap(Self.managedByText)].compactMap { $0 }.joined(separator: "\n")
    }

    private static func managedByText(_ managedBy: String) -> String? {
        switch managedBy {
        case "native": "Installed by Claude Code"
        case "brew": "Managed by Homebrew"
        case "uv": "Managed by uv"
        case "script": "Installed by its own script"
        case "system": "Part of macOS"
        default: nil
        }
    }

    // MARK: Trailing

    @ViewBuilder
    private func trailing(_ state: ToolRowState, key: RunKey?, progress: RunProgress?) -> some View {
        HStack(spacing: 8) {
            switch state {
            case .running:
                if let key, runner.offersStop(for: key) {
                    Button("Stop") { runner.stop() }
                        .help("Stop: " + (progress?.title ?? ""))
                }
            case .finished:
                if progress?.offersOutput == true {
                    Button(showsOutput ? "Hide Output" : "Show Output") {
                        withAnimation(reduceMotion ? nil : .default) { showsOutput.toggle() }
                    }
                }
                buttons
            case .upToDate:
                Text("Up to date")
                    .foregroundStyle(.secondary)
                buttons
            case .updateAvailable, .checkFailed, .unchecked, .notInstalled:
                buttons
            }
        }
    }

    @ViewBuilder
    private var buttons: some View {
        ForEach(ToolRowDisplay.actions(tool), id: \.id) { action in
            let button = tools.button(for: tool, action: action, runner: runner)
            Button(action.kind.value == .run ? button.title + "…" : button.title) { press(tool, action) }
                .disabled(!button.enabled)
                .help(button.help ?? "")
        }
    }

    // MARK: Copy lines

    private func copyLine(_ action: ToolAction) -> some View {
        let key = tool.id + action.id
        return VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 8) {
                Text(action.label)
                    .foregroundStyle(.secondary)
                Spacer(minLength: 8)
                Button(copied == key ? "Copied" : "Copy") {
                    copy(ToolRowDisplay.copyText(action), key)
                }
                if let site = action.site.flatMap(Self.webURL) {
                    Button("Open Site") { NSWorkspace.shared.open(site) }
                }
            }
            (Text(ToolRowDisplay.copyText(action)).font(.callout.monospaced())
                + Text(ToolRowDisplay.copyRemainder(action) ?? "").foregroundStyle(.secondary))
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
        }
        .font(.callout)
    }

    private static func webURL(_ text: String) -> URL? {
        guard let url = URL(string: text), url.scheme == "https" else { return nil }
        return url
    }
}
