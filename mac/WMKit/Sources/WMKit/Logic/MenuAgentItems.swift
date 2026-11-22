import Foundation

/// Which agent items the menu bar menu and the Dock menu offer.
public enum MenuAgentItems: Equatable, Sendable {
    /// Stop Agent… and Restart Agent.
    case running
    /// Start Agent, and Restart Agent dimmed.
    case stopped
    /// Start and Stop both: the agent writes a contract this app cannot read, but `wm ctl`
    /// still takes them.
    case startStop
    /// No Start, Stop or Restart: neither wm nor the watchdog has launchd's answer. The menu says
    /// so in `unknownLine` and offers Try Again, which reads `wm status` again.
    case unknown
    /// Dimmed Start, Stop and Restart: nothing has been read yet, or there is no wm with `wm ctl`.
    case unavailable

    public static let tryAgain = "Try Again"
    public static let unknownLine = "Agent state unknown - launchctl did not answer in time"
    public static let notReadLine = "Agent state unknown - tether has not answered yet"

    /// The job's state as the menu state reads it: `wm status`, else the watchdog's last pass
    /// while that is fresh.
    public static func evaluate(
        availability: WmAvailability, wm: WmStatus?, watchdog: WatchdogStatus?, now: Date
    ) -> MenuAgentItems {
        switch availability {
        case .unknown, .missing, .preContract: return .unavailable
        case .newerContract: return .startStop
        case .ready: break
        }
        guard wm != nil else { return .unavailable }
        switch AgentActions.runState(wm: wm, watchdog: watchdog, now: now) {
        case .on: return .running
        case .off: return .stopped
        case .unknown: return .unknown
        }
    }
}
