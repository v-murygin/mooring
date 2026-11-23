import AppKit
import ServiceManagement
import SwiftUI
import WMKit

/// How the agent shows in Login Items: the switch to or from this copy's launcher, the block macOS
/// keeps while the owner turned Tether off there, and what the launcher means for folder access.
struct LoginItemsSection: View {
    /// What holds the agent; nil while nothing does.
    let lockReason: String?

    @Environment(LauncherStore.self) private var launcher
    @Environment(StatusStore.self) private var status
    @Environment(ActionRunner.self) private var runner
    @Environment(SettingsRouter.self) private var router

    @State private var asking: LoginItemsSwitch?
    @State private var approved: LoginItemsSwitch?
    /// Why the last switch did not do what it asked, or why a routed one could not start.
    @State private var problem: String?

    private static let key = RunKey.agent(.loginItems)

    /// A switch waiting for the owner's answer.
    private struct LoginItemsSwitch: Identifiable {
        let direction: LauncherDirection
        let command: WmCommand
        let confirm: CommandConfirm

        var id: String { confirm.id }
    }

    var body: some View {
        Group {
            let row = LoginItemsRow.make(launcher.offer)
            if launcher.blocked || row != nil || runner.progress(for: Self.key) != nil {
                Section("Login Items") {
                    if launcher.blocked {
                        blockedRow
                    }
                    if let row {
                        offerRow(row)
                    }
                    RunProgressRow(key: Self.key)
                    if let problem {
                        Label(problem, systemImage: "xmark.circle.fill")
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
        .sheet(item: $asking, onDismiss: start) { request in
            CommandConfirmDialog(confirm: request.confirm, onConfirm: { approved = request })
        }
        .onChange(of: router.pendingAction, initial: true) { _, action in
            guard action == .loginItems, router.tab == .agent else { return }
            _ = router.takeAction()
            guard let button = LoginItemsRow.make(launcher.offer)?.button else { return }
            ask(button.direction)
        }
    }

    private var reason: String? { launcher.bootstrapReason(lockReason: lockReason) }

    private var blockedRow: some View {
        LabeledContent {
            Button(LoginItemsText.openLoginItems) { SMAppService.openSystemSettingsLoginItems() }
        } label: {
            Label(LoginItemsRow.blocked.text, systemImage: "exclamationmark.triangle.fill")
                .symbolRenderingMode(.multicolor)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    private func offerRow(_ row: LoginItemsRow) -> some View {
        LabeledContent {
            if let button = row.button {
                Button(button.title) { ask(button.direction) }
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

    /// The confirm first; a switch never runs past the block or another action.
    private func ask(_ direction: LauncherDirection) {
        if let reason {
            problem = reason
            return
        }
        problem = nil
        let command = LauncherConfirm.command(
            direction, ownLauncher: launcher.ownLauncher, watchdog: status.wm?.jobs.watchdog.plist ?? false
        )
        asking = LoginItemsSwitch(
            direction: direction, command: command,
            confirm: LauncherConfirm.make(direction, cli: status.cliName, command: command)
        )
    }

    /// Runs once the confirm has closed; the runner reads `wm status` again before it returns.
    private func start() {
        guard let request = approved else { return }
        approved = nil
        let title = request.direction == .toLauncher ? "Update Login Items" : "Start the agent without Tether"
        Task {
            let result = await runner.run(request.command, key: Self.key, title: title)
            guard result.ok, case .install(_, let choice) = request.command else { return }
            if !LauncherEligibility.switched(status.wm?.jobs, to: choice) {
                problem = LoginItemsText.notSwitched(request.direction)
            }
        }
    }
}
