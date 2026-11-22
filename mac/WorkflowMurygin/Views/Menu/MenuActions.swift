import AppKit
import SwiftUI
import WMKit

/// Open Panel, the agent's Start, Stop and Restart, Settings and Quit. The agent's items wait
/// while another action runs; while launchd did not answer there are none, only Try Again.
struct MenuActions: View {
    @Environment(MenuCommands.self) private var commands

    var body: some View {
        Divider()
        Button("Open Panel") { commands.openPanel() }
            .keyboardShortcut("o")
        switch commands.agentItems {
        case .running:
            Button("Stop Agent…") { commands.stopAgent() }
                .disabled(commands.locked)
            restart(enabled: true)
        case .stopped:
            Button("Start Agent") { commands.startAgent() }
                .disabled(commands.locked)
            restart(enabled: false)
        case .startStop, .unavailable:
            Button("Start Agent") { commands.startAgent() }
                .disabled(commands.locked)
            Button("Stop Agent…") { commands.stopAgent() }
                .disabled(commands.locked)
            restart(enabled: true)
        case .unknown(let line):
            Text(line)
            Button(MenuAgentItems.tryAgain) { commands.tryAgain() }
        }
        Divider()
        Button("Settings…") { commands.showSettings() }
            .keyboardShortcut(",")
        Divider()
        Button {
            NSApp.terminate(nil)
        } label: {
            Text(MenuCommands.quitTitle)
            Text("The agent keeps running")
        }
        .keyboardShortcut("q")
    }

    private func restart(enabled: Bool) -> some View {
        Button(commands.restartAsks ? "Restart Agent…" : "Restart Agent") { commands.restartAgent() }
            .disabled(commands.locked || !enabled)
    }
}
