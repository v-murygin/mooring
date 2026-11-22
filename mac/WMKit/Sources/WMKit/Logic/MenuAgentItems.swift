/// Which agent items the menu bar menu and the Dock menu offer.
public enum MenuAgentItems: Equatable, Sendable {
    /// Stop Agent… and Restart Agent.
    case running
    /// Start Agent, and Restart Agent dimmed.
    case stopped
    /// Start and Stop both: the agent writes a contract this app cannot read, but `wm ctl`
    /// still takes them.
    case startStop
    /// No Start, Stop or Restart: launchd did not answer, or nothing has been read yet. The
    /// menu says so and offers Try Again, which reads `wm status` again.
    case unknown(String)
    /// Dimmed Start, Stop and Restart: there is no wm with `wm ctl`.
    case unavailable

    public static let tryAgain = "Try Again"

    public static func evaluate(availability: WmAvailability, job: JobState?) -> MenuAgentItems {
        switch availability {
        case .missing, .preContract: return .unavailable
        case .newerContract: return .startStop
        case .unknown, .ready: break
        }
        switch AgentActions.runState(job) {
        case .on: return .running
        case .off: return .stopped
        case .unknown:
            return .unknown(job == nil
                ? "Agent: not read yet"
                : "Agent: unknown - launchctl did not answer in time")
        }
    }
}
