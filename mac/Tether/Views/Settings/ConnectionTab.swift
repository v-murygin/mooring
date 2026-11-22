import AppKit
import SwiftUI
import WMKit

struct ConnectionTab: View {
    @Environment(StatusStore.self) private var status
    @Environment(SettingsRouter.self) private var router
    @Environment(PairFlow.self) private var flow
    @Environment(ActionRunner.self) private var runner

    @State private var asksPairAgain = false
    @State private var showsPairSheet = false
    @State private var choosing = false

    var body: some View {
        let shown = status.connectionDisplay
        Form {
            if let refusal = flow.linkRefusal {
                linkRefused(refusal)
            }
            if shown.refused {
                tokenRefused
            }
            thisMac(shown)
            links(shown)
        }
        .formStyle(.grouped)
        .settingsPane()
        .onChange(of: router.pendingURL, initial: true) { takeLink() }
        .onChange(of: runner.shown == nil) { takeLink() }
        .onChange(of: router.pendingAction, initial: true) {
            if router.pendingAction == .pairAgain {
                _ = router.takeAction()
                startPairing()
            }
        }
        .alert("Pair this Mac again?", isPresented: $asksPairAgain, presenting: flow.startWarning) { _ in
            Button("Cancel", role: .cancel) { flow.reset() }
            Button("Pair Again") { showsPairSheet = true }
                .keyboardShortcut(.defaultAction)
        } message: { warning in
            Text(warning)
        }
        .sheet(isPresented: $showsPairSheet, onDismiss: pairSheetClosed) {
            PairSheet(flow: flow)
        }
    }

    // MARK: Sections

    private func linkRefused(_ refusal: PairLinkRefusal) -> some View {
        Section {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                Image(systemName: "exclamationmark.triangle.fill")
                    .foregroundStyle(.yellow)
                    .accessibilityHidden(true)
                Text(refusal.message)
                    .fixedSize(horizontal: false, vertical: true)
                Spacer(minLength: 12)
                Button("Pair…") {
                    flow.dismissLinkRefusal()
                    startPairing()
                }
                Button {
                    flow.dismissLinkRefusal()
                } label: {
                    Image(systemName: "xmark.circle.fill")
                        .foregroundStyle(.secondary)
                }
                .buttonStyle(.borderless)
                .help("Dismiss")
                .accessibilityLabel("Dismiss")
            }
        }
    }

    private var tokenRefused: some View {
        Section {
            HStack(alignment: .center, spacing: 8) {
                Image(systemName: "xmark.octagon.fill")
                    .foregroundStyle(.red)
                    .accessibilityHidden(true)
                VStack(alignment: .leading, spacing: 2) {
                    Text("The server refused this Mac's token")
                    Text("Pair it again with a new code from the panel's Machines > Add machine.")
                        .font(.callout)
                        .foregroundStyle(.secondary)
                }
                .accessibilityElement(children: .combine)
                Spacer(minLength: 12)
                Button("Pair Again…") { startPairing() }
            }
        }
    }

    private func thisMac(_ shown: ConnectionDisplay) -> some View {
        Section {
            LabeledContent("Server") {
                Text(shown.server ?? (shown.paired == false ? "None" : "Not known"))
                    .textSelection(.enabled)
            }
            if let machine = machineText(shown) {
                LabeledContent("Machine") {
                    Text(machine)
                        .textSelection(.enabled)
                }
            }
            LabeledContent {
                // While the server refuses the token, the note above holds the one Pair Again button.
                if !shown.refused {
                    Button(shown.paired == true ? "Pair Again…" : "Pair…") { startPairing() }
                        .disabled(pairRefusal != nil)
                        .help(pairRefusal ?? "")
                }
            } label: {
                Text("Pairing")
                Text(pairingNote(shown))
            }
            HStack {
                Spacer()
                Button("Open This Machine in the Panel") { open(shown.machineURL) }
                    .disabled(shown.machineURL == nil)
                // Before pairing, the built-in panel is where the code comes from.
                Button("Open Panel") { open(shown.panelURL ?? AppIdentity.builtInServer.appending(path: "")) }
            }
        }
    }

    private func links(_ shown: ConnectionDisplay) -> some View {
        Section {
            LabeledContent {
                StatusLineText(line: shown.heartbeat)
            } label: {
                Text("Server status")
                Text("The panel shows this Mac online while a heartbeat landed in the last 60 s.")
            }
            LabeledContent {
                StatusLineText(line: shown.panelLink)
            } label: {
                Text("Panel link")
                if shown.panelLink.tone == .warning {
                    Text("Sessions keep running; the panel's Terminal and Chat tabs wait for this link.")
                }
            }
        }
    }

    /// Why this agent cannot pair from the app: it is older or newer than the app.
    private var pairRefusal: String? {
        VersionCheck.refusal(.pair(code: "", server: ""), availability: status.availability)
    }

    private func machineText(_ shown: ConnectionDisplay) -> String? {
        switch (shown.machineName, shown.machineId) {
        case let (name?, id?): "\(name) (machine \(id))"
        case let (nil, id?): "Machine \(id)"
        case let (name?, nil): name
        case (nil, nil): nil
        }
    }

    private func pairingNote(_ shown: ConnectionDisplay) -> String {
        switch shown.paired {
        case true?: shown.machineId.map { "Paired as machine \($0)" } ?? "Paired"
        case false?: "Not paired: use a code from the panel's Machines > Add machine"
        case nil: "Not known until tether answers"
        }
    }

    private func open(_ url: URL?) {
        if let url {
            NSWorkspace.shared.open(url)
        }
    }

    // MARK: Pairing

    /// A link fills the sheet; while this Mac is paired the warning comes first. A link waits while
    /// the output sheet is up, since a window shows one sheet at a time.
    private func takeLink() {
        guard router.pendingURL != nil, runner.shown == nil, let url = router.takeURL() else { return }
        flow.receive(url)
        guard flow.linkRefusal == nil, !asksPairAgain, !showsPairSheet else { return }
        startPairing()
    }

    private func startPairing() {
        guard !choosing else { return }
        choosing = true
        Task {
            let start = await flow.start()
            choosing = false
            guard !asksPairAgain, !showsPairSheet else { return }
            switch start {
            case .warning: asksPairAgain = true
            case .sheet: showsPairSheet = true
            }
        }
    }

    /// The code goes with the sheet; after a pairing that worked the agent starts again.
    private func pairSheetClosed() {
        let paired = flow.paired != nil
        flow.reset()
        if paired {
            Task { await flow.runFollowUp() }
        }
    }
}

/// A state with a symbol of its own for each tone, so the color is never the only sign.
struct StatusLineText: View {
    let line: StatusLine

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 6) {
            Image(systemName: symbol)
                .foregroundStyle(color)
                .accessibilityHidden(true)
            Text(line.text)
                .foregroundStyle(line.tone == .unknown ? .secondary : .primary)
                .multilineTextAlignment(.trailing)
                .fixedSize(horizontal: false, vertical: true)
                .textSelection(.enabled)
        }
    }

    private var symbol: String {
        switch line.tone {
        case .ok: "checkmark.circle.fill"
        case .warning: "arrow.triangle.2.circlepath.circle.fill"
        case .problem: "xmark.circle.fill"
        case .unknown: "questionmark.circle"
        }
    }

    private var color: Color {
        switch line.tone {
        case .ok: .green
        case .warning: .orange
        case .problem: .red
        case .unknown: .secondary
        }
    }
}
