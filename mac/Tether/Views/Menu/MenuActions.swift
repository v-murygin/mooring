import AppKit
import SwiftUI
import WMKit

/// The icons beside the machine: the agent's Restart and Stop (or Start), Settings and Quit.
/// The agent's buttons wait while another action runs; while launchd did not answer there are
/// none, only Try Again, once in the whole window.
struct MenuControls: View {
    /// The banners above: one of them may already offer Try Again.
    let banners: [MenuBanner]
    @Environment(MenuCommands.self) private var commands

    var body: some View {
        HStack(spacing: 0) {
            agentButtons
            MenuIconButton(title: "Settings", symbol: "gearshape") {
                MenuWindow.close()
                commands.showSettings()
            }
            .keyboardShortcut(",")
            MenuIconButton(title: MenuCommands.quitTitle + " (agent keeps running)", symbol: "power") {
                NSApp.terminate(nil)
            }
            .keyboardShortcut("q")
        }
    }

    @ViewBuilder private var agentButtons: some View {
        switch commands.agentItems {
        case .running:
            restart(enabled: true)
            stop
        case .stopped:
            restart(enabled: false)
            start
        case .startStop, .unavailable:
            restart(enabled: true)
            start
            stop
        case .unknown:
            if !banners.contains(where: { $0.action == .refresh }) {
                MenuIconButton(title: MenuAgentItems.tryAgain, symbol: "arrow.triangle.2.circlepath") {
                    commands.tryAgain()
                }
            }
        }
    }

    private var start: some View {
        MenuIconButton(title: "Start Agent", symbol: "play.fill") {
            MenuWindow.close()
            commands.startAgent()
        }
        .disabled(commands.locked || commands.startBlocked)
    }

    private var stop: some View {
        MenuIconButton(title: "Stop Agent", symbol: "stop.fill") {
            MenuWindow.close()
            commands.stopAgent()
        }
        .disabled(commands.locked)
    }

    private func restart(enabled: Bool) -> some View {
        MenuIconButton(title: "Restart Agent", symbol: "arrow.clockwise") {
            MenuWindow.close()
            commands.restartAgent()
        }
        .disabled(commands.locked || !enabled)
    }
}
