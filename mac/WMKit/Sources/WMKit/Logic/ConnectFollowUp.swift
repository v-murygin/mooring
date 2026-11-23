/// After `tether join` or `tether pair` the agent must start again to use the new pairing.
public enum ConnectFollowUp {
    /// Installs the LaunchAgents with `launcher` when the agent's plist is missing, else restarts
    /// a running agent or starts a stopped one.
    public static func next(jobs: JobState?, running: Bool, launcher: LauncherChoice) -> WmCommand {
        guard let jobs, jobs.plist else { return .install(watchdog: true, launcher: launcher) }
        return running ? .ctl(.restart) : .ctl(.start)
    }
}
