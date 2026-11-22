import SwiftUI
import WMKit

/// The watchdog's job and its last pass: whether it runs, how often it restarted the agent,
/// whether it gave up, and what it did last.
struct WatchdogSection: View {
    let job: JobState?
    let file: WatchdogStatus?
    let now: () -> Date
    let locked: Bool
    let onInstall: () -> Void
    let onStart: () -> Void

    var body: some View {
        Section("Watchdog") {
            if job?.plist == false {
                LabeledContent {
                    Button("Install Watchdog…", action: onInstall)
                        .disabled(locked)
                        .lockedHelp(locked)
                } label: {
                    Text("Not installed")
                    Text(AgentActions.watchdogMissing)
                }
            } else {
                LabeledContent("Status", value: jobText)
            }
            if let file {
                LabeledContent("Last pass") {
                    TimelineView(.periodic(from: .now, by: 1)) { _ in
                        Text(Ages.ago(file.writtenAt, now: now()))
                    }
                }
                LabeledContent("Restarts in the last hour", value: "\(file.restartsLastHour)")
                if file.gaveUp {
                    LabeledContent {
                        Button("Start", action: onStart)
                            .disabled(locked)
                            .lockedHelp(locked)
                    } label: {
                        Label("Gave up restarting - start the agent to reset it", systemImage: "exclamationmark.triangle.fill")
                            .symbolRenderingMode(.multicolor)
                    }
                }
                if let action = file.lastAction {
                    LabeledContent("Last action", value: lastActionText(action))
                }
            }
        }
    }

    private var jobText: String {
        guard let job else { return "Not read yet" }
        switch job.running {
        case true?: return job.pid.map { "Running, pid \($0)" } ?? "Running"
        case false?: return job.loaded == false ? "Not loaded" : "Not running"
        case nil: return "Unknown - launchctl did not answer in time"
        }
    }

    /// "Start by you at 04:59 - done", "Restart by the watchdog at 10:42 - failed", "Gave up at 10:43".
    private func lastActionText(_ action: WatchdogAction) -> String {
        let time = action.at.map { " at " + Ages.clock($0) } ?? ""
        if action.action == "gave_up" {
            return "Gave up" + time
        }
        let name = action.action.prefix(1).uppercased() + action.action.dropFirst()
        let actor = switch action.actor {
        case "owner"?: " by you"
        case let other?: " by the \(other)"
        case nil: ""
        }
        return name + actor + time + (action.ok ? " - done" : " - failed")
    }
}
