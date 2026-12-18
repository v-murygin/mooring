/// What the follow-up of a pairing is called and what the Pair sheet says about it.
public enum PairFollowUp {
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

    /// What the Pair sheet says happens after Pair; nil is no follow-up while Login Items blocks the agent.
    public static func note(_ command: WmCommand?) -> String {
        switch command {
        case nil: "After pairing, turn Mooring on in Login Items to start the agent."
        case .install:
            "After pairing, the app installs the LaunchAgents of the agent and the watchdog, which start it."
        case .ctl(.start): "After pairing, the app starts the agent."
        default: "After pairing, the app restarts the agent so it uses the new pairing."
        }
    }
}
