import AppKit
import ServiceManagement
import SwiftUI
import WMKit

/// How the agent shows in Login Items: the switch to or from this copy's launcher, the block macOS
/// keeps while the owner turned Tether off there, and what the launcher means for folder access.
struct LoginItemsSection: View {
    /// What holds the agent; nil while nothing does.
    let lockReason: String?
    @Binding var switching: LoginItemsSwitching

    @Environment(LauncherStore.self) private var launcher
    @Environment(StatusStore.self) private var status
    @Environment(ActionRunner.self) private var runner

    var body: some View {
        let row = LoginItemsRow.make(launcher.offer)
        if launcher.blocked || row != nil || runner.progress(for: LoginItemsSwitching.key) != nil {
            Section("Login Items") {
                if launcher.blocked {
                    LoginItemsBlockedRow()
                }
                if let row {
                    offerRow(row)
                }
                RunProgressRow(key: LoginItemsSwitching.key)
                if let problem = switching.problem {
                    Label(problem, systemImage: "xmark.octagon.fill")
                        .symbolRenderingMode(.multicolor)
                        .textSelection(.enabled)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if row?.showsPrivacy == true {
                    privacyRow
                }
            }
        }
    }

    private var reason: String? { launcher.bootstrapReason(lockReason: lockReason) }

    private func offerRow(_ row: LoginItemsRow) -> some View {
        LabeledContent {
            if let button = row.button {
                Button(button.title) {
                    switching.ask(button.direction, launcher: launcher, status: status, lockReason: lockReason)
                }
                .disabled(reason != nil)
                .lockedHelp(reason)
            }
        } label: {
            Text(row.text)
                .textSelection(.enabled)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    private var privacyRow: some View {
        LabeledContent {
            Button(LoginItemsText.openPrivacySettings) { NSWorkspace.shared.open(LoginItemsText.privacySettings) }
        } label: {
            Text("Folder access")
            Text(LoginItemsText.privacy)
        }
    }
}

/// The line while macOS blocks the agent in Login Items, with the button that opens that pane.
struct LoginItemsBlockedRow: View {
    var body: some View {
        LabeledContent {
            Button(LoginItemsText.openLoginItems) { SMAppService.openSystemSettingsLoginItems() }
        } label: {
            Label(LoginItemsRow.blocked.text, systemImage: "exclamationmark.triangle.fill")
                .symbolRenderingMode(.multicolor)
                .fixedSize(horizontal: false, vertical: true)
        }
    }
}

/// A switch to or from this copy's launcher: the confirm it waits on and how the last one ended.
struct LoginItemsSwitching {
    static let key = RunKey.agent(.loginItems)

    struct Request: Identifiable {
        let direction: LauncherDirection
        let command: WmCommand
        let confirm: CommandConfirm

        var id: String { confirm.id }
    }

    var asking: Request?
    var approved: Request?
    /// Why the last switch did not do what it asked, or why one could not start.
    var problem: String?
    /// What the last switch asked for, until a status shows it done.
    var asked: LauncherChoice?

    /// The confirm first; a switch never runs past the Login Items block or another action.
    @MainActor
    mutating func ask(
        _ direction: LauncherDirection, launcher: LauncherStore, status: StatusStore, lockReason: String?
    ) {
        if let reason = launcher.bootstrapReason(lockReason: lockReason) {
            problem = reason
            return
        }
        problem = nil
        let command = LauncherConfirm.command(
            direction, ownLauncher: launcher.ownLauncher, watchdog: status.wm?.jobs.watchdog.plist ?? false
        )
        asking = Request(
            direction: direction, command: command,
            confirm: LauncherConfirm.make(direction, cli: status.cliName, command: command)
        )
    }
}

extension View {
    /// Hosts the Login Items confirm, its run and the menu's route to it on a view that always shows.
    func hostsLoginItemsSwitch(_ switching: Binding<LoginItemsSwitching>, lockReason: String?) -> some View {
        modifier(LoginItemsSwitchHost(switching: switching, lockReason: lockReason))
    }
}

private struct LoginItemsSwitchHost: ViewModifier {
    @Binding var switching: LoginItemsSwitching
    let lockReason: String?

    @Environment(LauncherStore.self) private var launcher
    @Environment(StatusStore.self) private var status
    @Environment(ActionRunner.self) private var runner
    @Environment(SettingsRouter.self) private var router

    func body(content: Content) -> some View {
        content
            .sheet(item: $switching.asking, onDismiss: start) { request in
                CommandConfirmDialog(confirm: request.confirm, onConfirm: { switching.approved = request })
            }
            .onChange(of: router.pendingAction, initial: true) { _, action in
                guard action == .loginItems, router.tab == .agent else { return }
                _ = router.takeAction()
                guard let button = LoginItemsRow.make(launcher.offer)?.button else { return }
                switching.ask(button.direction, launcher: launcher, status: status, lockReason: lockReason)
            }
            .onChange(of: launcher.offer) {
                // A later status that shows the switch done takes its error away.
                if let asked = switching.asked, LauncherEligibility.switched(status.wm?.jobs, to: asked) {
                    switching.problem = nil
                    switching.asked = nil
                }
            }
    }

    /// Runs once the confirm has closed; the runner reads `wm status` again before it returns.
    private func start() {
        guard let request = switching.approved else { return }
        switching.approved = nil
        let title = request.direction == .toLauncher ? "Update Login Items" : "Start the agent without Tether"
        Task {
            let result = await runner.run(request.command, key: LoginItemsSwitching.key, title: title)
            guard result.ok, case .install(_, let choice) = request.command else { return }
            if LauncherEligibility.switched(status.wm?.jobs, to: choice) {
                switching.asked = nil
            } else {
                switching.asked = choice
                switching.problem = LoginItemsText.notSwitched(request.direction)
            }
        }
    }
}
