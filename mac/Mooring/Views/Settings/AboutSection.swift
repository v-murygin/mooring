import SwiftUI
import WMKit

/// The last group of Settings > General: one line with the versions and the update button, the
/// progress while an update downloads, and a note only when the versions do not match.
struct AboutSection: View {
    @Environment(StatusStore.self) private var status
    @Environment(SettingsRouter.self) private var router
    @Environment(AppUpdater.self) private var updater
    @Environment(LauncherStore.self) private var launcher
    @Environment(Preferences.self) private var preferences

    var body: some View {
        let app = AppIdentity.version
        let running = status.agent.flatMap { SemVer($0.agentVersion) }
        let onDisk = status.wm.flatMap { SemVer($0.wmVersion) }
        let verdict = VersionCheck.verdict(
            app: app, agent: status.agent, wm: status.wm, availability: status.availability
        )
        Section {
            update(app: app)
            Picker(selection: Binding(
                get: { preferences.appUpdatesAutomatic },
                set: { preferences.appUpdatesAutomatic = $0 }
            )) {
                Text("Manual").tag(false)
                Text("Automatic").tag(true)
            } label: {
                Text("Updates")
            }
            .help(preferences.appUpdatesAutomatic
                ? "A new release installs itself once no session runs, the agent with it."
                : "Mooring says when a release is out; you install it.")
            if let updated = updater.updatedTo {
                Label(AppUpdateState.updatedLine(updated), systemImage: "checkmark.circle.fill")
                    .foregroundStyle(.green)
            }
            if let message = verdict.message(app: app, running: running, onDisk: onDisk) {
                HStack {
                    Label(message, systemImage: "exclamationmark.circle")
                        .foregroundStyle(.secondary)
                    Spacer()
                    if let title = verdict.updateAgentTitle {
                        // An agent update reloads the jobs: it waits behind the Login Items switch.
                        let blocked = launcher.bootstrapReason(lockReason: nil)
                        Button(title) { router.open(.agent, action: .updateAgent) }
                            .disabled(blocked != nil)
                            .lockedHelp(blocked)
                    }
                }
            }
            if case .appOlder(let agent) = verdict {
                AppUpdateLines(version: agent)
            }
        }
        .onChange(of: router.pendingAction, initial: true) { takeRoutedUpdate() }
        .alert(
            updater.readyAlert.map { AppUpdateText.readyTitle($0.version) } ?? "",
            isPresented: Binding(
                get: { updater.showsReadyAlert },
                set: { if !$0 { updater.dismissReadyAlert() } }
            )
        ) {
            Button(AppUpdateText.later, role: .cancel) {}
            Button(AppUpdateText.relaunch) { updater.relaunch() }
                .keyboardShortcut(.defaultAction)
        } message: {
            Text(AppUpdateText.readyMessage)
        }
    }

    // MARK: The app update

    @ViewBuilder
    private func update(app: SemVer) -> some View {
        let state = updater.state
        VStack(alignment: .leading, spacing: 6) {
            HStack(alignment: .firstTextBaseline, spacing: 8) {
                VStack(alignment: .leading, spacing: 2) {
                    Text(VersionCheck.aboutLine(
                        app: app, running: status.agent?.agentVersion, onDisk: status.wm?.wmVersion,
                        availability: status.availability, cli: status.cliName
                    ))
                    .textSelection(.enabled)
                    // Idle says only the app version, which the line above already has.
                    if state != .idle {
                        line(state, app: app)
                            .font(.callout)
                            .foregroundStyle(.secondary)
                    }
                }
                Spacer(minLength: 12)
                if let button = state.button {
                    updateButton(button, state: state)
                }
            }
            if let fraction = state.fraction {
                ProgressView(value: fraction)
                    .progressViewStyle(.linear)
                    .accessibilityLabel(state.line(app: app))
            }
            if case .failed(let failure) = state, failure.byHand {
                AppUpdateLines(version: failure.release?.version)
            }
        }
    }

    @ViewBuilder
    private func line(_ state: AppUpdateState, app: SemVer) -> some View {
        let text = state.line(app: app)
        switch state {
        case .checking, .verifying, .installing:
            HStack(spacing: 8) {
                ProgressView()
                    .controlSize(.small)
                Text(text)
                    .foregroundStyle(.secondary)
            }
            .accessibilityElement(children: .combine)
        case .failed, .needsGh:
            Label(text, systemImage: "exclamationmark.circle")
                .fixedSize(horizontal: false, vertical: true)
                .textSelection(.enabled)
        case .available, .ready:
            Label(text, systemImage: "arrow.down.circle")
        case .idle, .upToDate, .downloading:
            Text(text)
                .monospacedDigit()
        }
    }

    @ViewBuilder
    private func updateButton(_ button: AppUpdateButton, state: AppUpdateState) -> some View {
        let blocked = updater.blockedReason
        switch button {
        case .check, .update, .tryAgain:
            Button(button.title) { start(button, state: state) }
                .disabled(blocked != nil)
                .lockedHelp(blocked)
        case .stop:
            Button(button.title) { updater.stop() }
                .help("Stop the download")
        case .relaunch:
            Button(button.title) { updater.relaunch() }
                .disabled(blocked != nil)
                .help(blocked ?? AppUpdateText.readyMessage)
        case .openTools:
            Button(button.title) { router.open(.tools) }
        }
    }

    private func start(_ button: AppUpdateButton, state: AppUpdateState) {
        Task {
            switch (button, state) {
            case (.update, _):
                await updater.download()
            case (.tryAgain, .failed(let failure)) where failure.release != nil:
                await updater.download()
            default:
                await updater.check(manual: true)
            }
        }
    }

    /// The menu's Update Mooring: start the download, its progress here.
    private func takeRoutedUpdate() {
        guard router.tab == .general, router.pendingAction == .updateApp else { return }
        _ = router.takeAction()
        Task { await updater.download() }
    }
}
