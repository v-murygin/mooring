/// After `mooring join` or `mooring pair` the agent must start again to use the new pairing.
public enum ConnectFollowUp {
    /// Installs the LaunchAgents with `launcher` when the agent's plist is missing, else restarts
    /// a running agent or starts a stopped one.
    public static func next(jobs: JobState?, running: Bool, launcher: LauncherChoice) -> WmCommand {
        guard let jobs, jobs.plist else { return .install(watchdog: true, launcher: launcher) }
        return running ? .ctl(.restart) : .ctl(.start)
    }

    /// As above; nil while macOS blocks the jobs in Login Items and the command would load them.
    public static func next(jobs: JobState?, running: Bool, launcher: LauncherChoice, blocked: Bool) -> WmCommand? {
        let command = next(jobs: jobs, running: running, launcher: launcher)
        return blocked && LoginItemsGate.loads(command) ? nil : command
    }
}
