import AppKit
import SwiftUI
import WMKit

/// Ask to connect this Mac, then wait while the owner compares the code and approves it in the
/// panel. Closing the sheet while it waits withdraws the request.
struct ConnectSheet: View {
    @Bindable var flow: JoinFlow
    /// Closes this sheet and opens the Pair sheet.
    let pairWithCode: () -> Void
    @Environment(ActionRunner.self) private var runner
    @Environment(LauncherStore.self) private var launcher
    @Environment(\.dismiss) private var dismiss
    @FocusState private var nameFocused: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text("Connect This Mac")
                .font(.headline)
            content
            buttons
        }
        .padding(20)
        .frame(width: 460)
        .onDisappear { flow.cancel() }
        .onChange(of: flow.state) { old, new in
            if let text = JoinText.announcement(from: old, to: new, host: flow.requestHost) {
                AccessibilityNotification.Announcement(text).post()
            }
        }
    }

    @ViewBuilder
    private var content: some View {
        switch flow.state {
        case .editing, .failed, .unsupported:
            editing
        case .waiting(let fingerprint, let endsAt, let reachable):
            waiting(fingerprint: fingerprint, endsAt: endsAt, reachable: reachable)
        case .connected(let name):
            VStack(alignment: .leading, spacing: 12) {
                outcome(JoinText.connected(name: name), symbol: "checkmark.circle.fill", color: .green)
                // The agent starts again with the new pairing; the same run shows in the Connection tab.
                if let followUp = runner.progress(for: .connection) {
                    VStack(alignment: .leading, spacing: 6) {
                        Text(followUp.title)
                            .font(.callout)
                            .foregroundStyle(.secondary)
                        RunProgressRow(key: .connection)
                    }
                    .padding(.leading, 38)
                } else if flow.followUpBlocked, launcher.blocked {
                    LoginItemsBlockedRow()
                        .padding(.leading, 38)
                }
            }
        case .denied:
            outcome(JoinText.denied, symbol: "xmark.circle.fill", color: .red)
        case .expired:
            outcome(JoinText.expired, symbol: "clock.badge.exclamationmark.fill", color: .orange)
        }
    }

    // MARK: Editing

    private var editing: some View {
        VStack(alignment: .leading, spacing: 16) {
            Text("The panel lists the request with a code. Approve it there, and this Mac connects without "
                + "a code to copy.")
                .foregroundStyle(.secondary)
                .fixedSize(horizontal: false, vertical: true)
            Form {
                TextField(text: $flow.name, prompt: Text("MacBook")) {
                    Text("Name:")
                }
                .frame(width: 260)
                .focused($nameFocused)
                .onSubmit(ask)
                if let tooLong = NameRule.message(flow.nameCheck) {
                    Text(tooLong)
                        .font(.callout)
                        .foregroundStyle(.secondary)
                }
                if !flow.usesOtherServer {
                    LabeledContent("Server:") {
                        Text(AppIdentity.builtInServer.host() ?? "")
                            .textSelection(.enabled)
                    }
                }
                DisclosureGroup("Other server", isExpanded: $flow.usesOtherServer) {
                    TextField("Server", text: $flow.otherServer, prompt: Text("https://…"))
                        .labelsHidden()
                        .frame(width: 260)
                }
                .disclosureGroupStyle(ControlColumnDisclosure())
            }
            .formStyle(.columns)
            .disabled(flow.asking)
            if let problem {
                note(problem.text, symbol: problem.symbol, color: problem.color)
            }
        }
        .onAppear { nameFocused = true }
    }

    private var problem: (text: String, symbol: String, color: Color)? {
        switch flow.state {
        case .failed(let message): (message, "xmark.circle.fill", .red)
        case .unsupported(let message): (message, "exclamationmark.triangle.fill", .yellow)
        default: flow.blocker.map { ($0, "exclamationmark.triangle.fill", .yellow) }
        }
    }

    // MARK: Waiting

    private func waiting(fingerprint: String, endsAt: Date, reachable: Bool) -> some View {
        VStack(alignment: .leading, spacing: 14) {
            Text(fingerprint)
                .font(.system(size: 34, weight: .semibold, design: .monospaced))
                .tracking(2)
                .textSelection(.enabled)
                .frame(maxWidth: .infinity)
                .padding(.vertical, 14)
                .background(.quaternary.opacity(0.6), in: .rect(cornerRadius: 10))
                .accessibilityLabel("Code " + JoinText.spelled(fingerprint))
            Text(JoinText.waiting(name: flow.requestName ?? flow.name, endsAt: endsAt))
                .fixedSize(horizontal: false, vertical: true)
            if !reachable {
                note(
                    JoinText.unreachable(host: flow.requestHost),
                    symbol: "exclamationmark.triangle.fill", color: .yellow
                )
            }
        }
    }

    // MARK: Shared

    private func outcome(_ text: String, symbol: String, color: Color) -> some View {
        HStack(alignment: .center, spacing: 10) {
            Image(systemName: symbol)
                .font(.title2)
                .foregroundStyle(color)
                .accessibilityHidden(true)
            Text(text)
                .font(.title3)
                .fixedSize(horizontal: false, vertical: true)
                .textSelection(.enabled)
        }
    }

    private func note(_ text: String, symbol: String, color: Color) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Image(systemName: symbol)
                .foregroundStyle(color)
                .accessibilityHidden(true)
            Text(text)
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    // MARK: Buttons

    private var buttons: some View {
        HStack {
            leading
            Spacer()
            trailing
        }
    }

    @ViewBuilder
    private var leading: some View {
        if flow.asking {
            ProgressView()
                .controlSize(.small)
                .accessibilityLabel("Waiting for approval in the panel")
        } else if flow.state.defaultButton == .askToConnect {
            Button(JoinButton.pairWithCode.title, action: pairWithCode)
                .buttonStyle(.link)
        }
    }

    @ViewBuilder
    private var trailing: some View {
        let main = flow.state.defaultButton
        if main != .done {
            Button("Cancel") { dismiss() }
                .keyboardShortcut(.cancelAction)
        }
        Button(main.title) { press(main) }
            .keyboardShortcut(.defaultAction)
            .disabled((main == .askToConnect && !flow.canAsk) || (main == .askAgain && !flow.canAskAgain))
            .help(main == .askAgain ? flow.blocker ?? "" : "")
    }

    private func press(_ button: JoinButton) {
        switch button {
        case .askToConnect: ask()
        case .pairWithCode: pairWithCode()
        case .openPanel: NSWorkspace.shared.open(flow.panelURL)
        case .done: dismiss()
        case .askAgain: Task { await flow.askAgain() }
        }
    }

    private func ask() {
        guard flow.canAsk else { return }
        Task { await flow.ask() }
    }
}
