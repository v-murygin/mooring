/// After `wm pair` the agent must start again to use the new pairing.
public enum PairFollowUp {
    /// Installs the LaunchAgents when the agent's plist is missing, else restarts a running
    /// agent or starts a stopped one.
    public static func next(jobs: JobState?, running: Bool) -> WmCommand {
        guard let jobs, jobs.plist else { return .install(watchdog: true) }
        return running ? .ctl(.restart) : .ctl(.start)
    }

    /// A job launchd did not describe is not taken for stopped: a restart of it says what is wrong.
    public static func running(_ job: JobState?) -> Bool {
        guard let job else { return false }
        return job.running ?? (job.loaded != false)
    }

    public static func title(_ command: WmCommand) -> String {
        switch command {
        case .install: "Install the LaunchAgents"
        case .ctl(.start): "Start the agent"
        default: "Restart the agent"
        }
    }

    /// What the Pair sheet says happens after Pair.
    public static func note(_ command: WmCommand) -> String {
        switch command {
        case .install:
            "After pairing, the app installs the LaunchAgents of the agent and the watchdog, which start it."
        case .ctl(.start): "After pairing, the app starts the agent."
        default: "After pairing, the app restarts the agent so it uses the new pairing."
        }
    }
}
