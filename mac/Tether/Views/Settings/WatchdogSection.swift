import SwiftUI
import WMKit

/// The watchdog's job and its last pass: whether it runs, how often it restarted the agent,
/// whether it gave up, and what it did last.
struct WatchdogSection<Line: View>: View {
    let job: JobState?
    let file: WatchdogStatus?
    let now: () -> Date
    /// What holds the agent; nil while nothing does.
    let lockReason: String?
    /// Why Start waits; nil when it can run.
    let startReason: String?
    let onInstall: () -> Void
    let onStart: () -> Void
    /// How a Start from this section went.
    @ViewBuilder let line: Line

    var body: some View {
        Section {
            if job?.plist == false {
                LabeledContent {
                    Button("Install Watchdog…", action: onInstall)
                        .disabled(lockReason != nil)
                        .lockedHelp(lockReason)
                } label: {
                    Text("Not installed")
                    Text(AgentActions.watchdogMissing)
                }
            } else {
                LabeledContent("Watchdog") {
                    TimelineView(.periodic(from: .now, by: 1)) { _ in
                        Text(summary)
                            .monospacedDigit()
                    }
                }
                .help(help)
            }
            if let file {
                if file.gaveUp {
                    LabeledContent {
                        Button("Start", action: onStart)
                            .disabled(startReason != nil)
                            .lockedHelp(startReason)
                    } label: {
                        Label("Gave up restarting - start the agent to reset it", systemImage: "exclamationmark.triangle.fill")
                            .symbolRenderingMode(.multicolor)
                    }
                }
            }
            line
        }
    }

    /// "Running · last pass 2 s ago · 0 restarts", the restarts of the last hour.
    private var summary: String {
        guard let file else { return jobText }
        return [jobText, "last pass " + Ages.ago(file.writtenAt, now: now()),
                "\(file.restartsLastHour) restarts"].joined(separator: " · ")
    }

    private var help: String {
        let restarts = "Restarts count the last hour."
        guard let action = file?.lastAction else { return restarts }
        return restarts + " Last action: " + lastActionText(action)
    }

    private var jobText: String {
        guard let job else { return "Not read yet" }
        switch job.running {
        case true?: return "Running"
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
