import AppKit
import SwiftUI
import WMKit

struct ConnectionTab: View {
    @Environment(StatusStore.self) private var status
    @Environment(SettingsRouter.self) private var router
    @Environment(PairFlow.self) private var flow
    @Environment(JoinFlow.self) private var join
    @Environment(RenameFlow.self) private var rename
    @Environment(ActionRunner.self) private var runner
    @Environment(LauncherStore.self) private var launcher

    @State private var asksPairAgain = false
    @State private var showsPairSheet = false
    @State private var choosing = false
    @State private var asksConnectAgain = false
    @State private var showsConnectSheet = false
    /// The Connect sheet closed for the Pair sheet.
    @State private var pairsInstead = false
    @State private var showsRenameSheet = false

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
        .onChange(of: router.pendingAction, initial: true) {
            switch router.pendingAction {
            case .pairAgain?:
                _ = router.takeAction()
                startPairing()
            case .connect?:
                _ = router.takeAction()
                startConnecting()
            default:
                break
            }
        }
        .onChange(of: shown.machineName) { rename.readingChanged(to: shown.machineName) }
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
        .alert("Connect this Mac again?", isPresented: $asksConnectAgain, presenting: join.warning) { _ in
            Button("Cancel", role: .cancel) {}
            Button("Connect Again") { showsConnectSheet = true }
                .keyboardShortcut(.defaultAction)
        } message: { warning in
            Text(warning)
        }
        // While the Connect sheet is open, routes and links wait: leaving the tab would close the
        // sheet and with it the request the owner is about to approve.
        .onChange(of: showsConnectSheet) { _, shown in
            if shown { router.hold() }
        }
        // However the tab goes away, routes are never left waiting.
        .onDisappear { router.release() }
        .sheet(isPresented: $showsConnectSheet, onDismiss: connectSheetClosed) {
            ConnectSheet(flow: join) {
                pairsInstead = true
                showsConnectSheet = false
            }
            .environment(runner)
        }
        .sheet(isPresented: $showsRenameSheet) {
            RenameSheet(flow: rename)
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
            if shown.paired == true {
                nameRow(shown)
            }
            LabeledContent("Pairing") {
                HStack(spacing: 10) {
                    Text(pairingState(shown))
                        .foregroundStyle(shown.paired == true ? .primary : .secondary)
                    // While the server refuses the token, the note above holds the one Pair Again button.
                    if !shown.refused {
                        let offer = ConnectOffer.evaluate(status.wm)
                        Button(offer.title) { offer == .code ? startPairing() : startConnecting() }
                            .disabled(pairRefusal != nil)
                            .help(pairRefusal ?? "")
                    }
                }
            }
            .help(pairingNote(shown))
            RunProgressRow(key: .connection)
            // The pairing went through; starting the agent waits for the owner's Login Items switch.
            if launcher.blocked, flow.followUpBlocked || join.followUpBlocked {
                LoginItemsBlockedRow()
            }
            HStack {
                Spacer()
                // This machine's page once paired; before that the built-in panel, where the code comes from.
                Button("Open in Panel") {
                    open(shown.machineURL ?? shown.panelURL ?? AppIdentity.builtInServer.appending(path: ""))
                }
            }
        }
    }

    private func links(_ shown: ConnectionDisplay) -> some View {
        Section {
            LabeledContent {
                StatusLineText(line: shown.heartbeat)
            } label: {
                Text("Server status")
            }
            .help("The panel shows this Mac online while a heartbeat landed in the last 60 s.")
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

    private func nameRow(_ shown: ConnectionDisplay) -> some View {
        let name = rename.shownName(reading: shown.machineName)
        return LabeledContent("Name") {
            HStack(spacing: 10) {
                Text(name ?? "Not known")
                    .foregroundStyle(name == nil ? .secondary : .primary)
                    .textSelection(.enabled)
                switch RenameOffer.evaluate(status.wm, display: shown) {
                case .rename:
                    Button("Rename…") {
                        rename.begin(current: name)
                        showsRenameSheet = true
                    }
                    .disabled(rename.blocker != nil)
                    .help(rename.blocker ?? "")
                case .inPanel(let url):
                    Button(RenameOffer.inPanelTitle) { open(url) }
                case .none:
                    EmptyView()
                }
            }
        }
    }

    /// Why this agent cannot pair from the app: it is older or newer than the app.
    private var pairRefusal: String? {
        VersionCheck.refusal(.pair(code: "", server: ""), availability: status.availability)
    }

    private func pairingState(_ shown: ConnectionDisplay) -> String {
        switch shown.paired {
        case true?: shown.machineId.map { "Machine \($0)" } ?? "Paired"
        case false?: "Not paired"
        case nil: "Unknown"
        }
    }

    private func pairingNote(_ shown: ConnectionDisplay) -> String {
        switch shown.paired {
        case true?: shown.machineId.map { "Paired as machine \($0)" } ?? "Paired"
        case false?:
            ConnectOffer.evaluate(status.wm) == .code
                ? "Not paired: use a code from the panel's Machines > Add machine"
                : "Not paired: ask to connect, then approve this Mac in the panel"
        case nil: "Not known until tether answers"
        }
    }

    private func open(_ url: URL?) {
        if let url {
            NSWorkspace.shared.open(url)
        }
    }

    // MARK: Pairing

    /// A link fills the sheet; while this Mac is paired the warning comes first.
    private func takeLink() {
        guard router.pendingURL != nil, let url = router.takeURL() else { return }
        flow.receive(url)
        guard flow.linkRefusal == nil, !asksPairAgain, !showsPairSheet else { return }
        startPairing()
    }

    private func startPairing() {
        guard !choosing, !showsConnectSheet else { return }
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

    // MARK: Connecting

    /// While this Mac is paired the warning comes first.
    private func startConnecting() {
        guard !asksConnectAgain, !showsConnectSheet, !showsPairSheet else { return }
        join.reset()
        if join.warning == nil {
            showsConnectSheet = true
        } else {
            asksConnectAgain = true
        }
    }

    /// A Mac that connected starts its agent again from the sheet itself; Pair with a Code Instead…
    /// opens the Pair sheet straight away, past the warning the owner has already read.
    private func connectSheetClosed() {
        router.release()
        if pairsInstead {
            pairsInstead = false
            showsPairSheet = true
        }
        takeLink()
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
