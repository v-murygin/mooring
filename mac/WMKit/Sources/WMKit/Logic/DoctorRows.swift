/// What a doctor fix button does: a `wm ctl` here, or the tab that owns the action, which asks
/// first where it always does.
public enum DoctorFixTarget: Equatable, Sendable {
    case ctl(CtlAction)
    /// A Settings tab, with the action it starts once it shows.
    case open(SettingsTab, SettingsAction?)
    /// `mooring accounts signin <agent> <id>` in a Terminal window, through `SignInTerminalFile`.
    case signIn(agent: String, id: Int)
}

public enum DoctorRowStatus: Equatable, Sendable {
    case failed(DoctorSeverity)
    /// launchctl did not answer in time, so the check could not tell.
    case unknown
    case passed
}

/// The doctor's checks as the Diagnostics tab lists them: the failing ones first, errors
/// before warnings before notes; then the ones nobody could tell; then the passed ones.
public struct DoctorRows: Equatable, Sendable {
    public static let unknownPrefix = "Unknown:"

    public let problems: [DoctorCheck]
    public let unknown: [DoctorCheck]
    public let passed: [DoctorCheck]

    public init(_ report: DoctorReport) {
        let rank: [DoctorSeverity: Int] = [.error: 0, .warn: 1, .info: 2]
        let failing = report.checks.enumerated().filter { !$0.element.ok }
        problems = failing
            .sorted { (rank[$0.element.level]!, $0.offset) < (rank[$1.element.level]!, $1.offset) }
            .map(\.element)
        unknown = report.checks.filter { Self.status(of: $0) == .unknown }
        passed = report.checks.filter { Self.status(of: $0) == .passed }
    }

    public static func status(of check: DoctorCheck) -> DoctorRowStatus {
        if !check.ok {
            return .failed(check.level)
        }
        return check.detail?.hasPrefix(unknownPrefix) == true ? .unknown : .passed
    }

    public var summary: String {
        let errors = problems.count { $0.level == .error }
        let warnings = problems.count { $0.level == .warn }
        var parts: [String] = []
        if errors > 0 {
            parts.append(errors == 1 ? "1 problem" : "\(errors) problems")
        }
        if warnings > 0 {
            parts.append(warnings == 1 ? "1 warning" : "\(warnings) warnings")
        }
        if parts.isEmpty {
            if problems.isEmpty, unknown.isEmpty {
                return "All checks passed"
            }
            parts.append("No problems found")
        }
        if !unknown.isEmpty {
            parts.append("\(unknown.count) unknown")
        }
        return parts.joined(separator: ", ")
    }

    /// The fix button's title: the agent's label, with an ellipsis where the action asks or opens a
    /// sheet before it acts. A restart asks while sessions run.
    public static func buttonTitle(_ label: String, target: DoctorFixTarget, restartAsks: Bool) -> String {
        let asks = switch target {
        case .ctl(.restart): restartAsks
        case .ctl: false
        case .open(_, .pairAgain?), .open(_, .installWatchdog?), .open(_, .runTool?): true
        case .open: false
        case .signIn: false
        }
        return asks ? label + "…" : label
    }

    /// The action behind a check's fix; nil for one this app has no button for. `tool:cswap` is
    /// the access check on `cswap_reads` and the install on the missing tool, in the Agents tab;
    /// `tool:<id>` installs, `tool:<id>:update` updates: a built-in agent on its page in Agents,
    /// any other tool in Tools. `open_settings:agents:<id>`
    /// opens that agent's page. `signin:<agent>:<id>` checks only the shape here:
    /// `SignInTerminalFile` refuses an agent the status does not list.
    public static func target(forFix id: String, check: String) -> DoctorFixTarget? {
        switch id {
        case "start": return .ctl(.start)
        case "restart": return .ctl(.restart)
        case "repair": return .open(.agent, .repair)
        case "install_watchdog": return .open(.agent, .installWatchdog)
        case "pair": return .open(.connection, .pairAgain)
        case "tool:cswap" where check == "cswap_reads": return .open(.agents, .checkCswap)
        case "tool:cswap": return .open(.agents, .runTool(id: "cswap", action: "install"))
        case "tool:cswap:update": return .open(.agents, .runTool(id: "cswap", action: "update"))
        default: break
        }
        let parts = id.split(separator: ":", omittingEmptySubsequences: false).map(String.init)
        switch parts.first {
        case "tool" where parts.count == 2 && !parts[1].isEmpty:
            return .open(toolTab(parts[1]), .runTool(id: parts[1], action: "install"))
        case "tool" where parts.count == 3 && !parts[1].isEmpty && parts[2] == "update":
            return .open(toolTab(parts[1]), .runTool(id: parts[1], action: "update"))
        case "signin" where parts.count == 3 && !parts[1].isEmpty:
            guard let account = Int(parts[2]), account > 0 else { return nil }
            return .signIn(agent: parts[1], id: account)
        default: break
        }
        if parts.first == "open_settings", parts.count >= 2, let tab = SettingsTab(rawValue: parts[1]) {
            if tab == .agents, parts.count == 3, !parts[2].isEmpty {
                return .open(.agents, .showAgent(parts[2]))
            }
            return parts.count == 2 ? .open(tab, nil) : nil
        }
        return nil
    }

    private static func toolTab(_ id: String) -> SettingsTab {
        CustomAgentEdit.builtIn.contains(id) ? .agents : .tools
    }
}
