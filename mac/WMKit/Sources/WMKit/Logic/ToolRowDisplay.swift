import Foundation

public enum ToolStatus: Equatable, Sendable {
    case found
    /// Not found, and the agent cannot work without it.
    case missingRequired
    case missingOptional
}

/// What a row's button shows: whether it can be pressed and, when it cannot, why.
public struct ToolButton: Equatable, Sendable {
    public let title: String
    public let enabled: Bool
    public let help: String?
}

/// Why every button waits.
public enum ToolLock: Equatable, Sendable {
    /// An action of this app holds the agent; the text names it.
    case action(String)
    /// The cswap access check is waiting on the Keychain.
    case accessCheck
    /// Another wm action holds the control lock.
    case agentBusy(String?)

    public var help: String {
        switch self {
        case .action(let reason): reason
        case .accessCheck: BusyReason.cswapCheck
        case .agentBusy(let action): action.map { "The agent is busy: \($0)" } ?? "The agent is busy"
        }
    }
}

public enum DerivedToolAction: Equatable, Sendable {
    case repair
    case updateAgent
    /// Reads the hooks: no doctor report yet.
    case check

    public var title: String {
        switch self {
        case .repair: "Repair"
        case .updateAgent: "Update Agent"
        case .check: "Check"
        }
    }
}

/// A row that is not a `wm tools` entry: the hooks and wm itself.
public struct DerivedToolRow: Equatable, Sendable, Identifiable {
    public let id: String
    public let name: String
    /// "13 of 13", "0.5.0"; nil while it is not known.
    public let value: String?
    /// nil while it is not known: shown neutral, never as a pass.
    public let status: ToolStatus?
    public let action: DerivedToolAction?
}

public enum ToolRowDisplay {
    public static let notChecked = "Not checked yet"

    public static func status(_ tool: ToolRow) -> ToolStatus {
        if tool.found { return .found }
        return tool.required ? .missingRequired : .missingOptional
    }

    /// `lock` is set while another action runs: every button waits.
    public static func button(_ action: ToolAction, lock: ToolLock?) -> ToolButton {
        if action.kind.value == nil {
            return ToolButton(title: action.label, enabled: false, help: "This app cannot run this action")
        }
        if !action.runnable {
            return ToolButton(title: action.label, enabled: false, help: action.unavailable ?? "Not available")
        }
        if let lock {
            return ToolButton(title: action.label, enabled: false, help: lock.help)
        }
        return ToolButton(title: action.label, enabled: true, help: nil)
    }

    /// The line to paste into Terminal. A display such as "claude, then /login" names more
    /// than one step; only the command goes on the pasteboard.
    public static func copyText(_ action: ToolAction) -> String {
        action.display.components(separatedBy: ", then ").first ?? action.display
    }

    /// Why a missing tool cannot be installed from here, as a sentence: "Needs Homebrew".
    public static func unavailableLine(_ tool: ToolRow) -> String? {
        guard !tool.found,
              let reason = tool.actions.first(where: { !$0.runnable && $0.unavailable != nil })?.unavailable
        else { return nil }
        return reason.prefix(1).uppercased() + reason.dropFirst()
    }

    /// The part of a copy line after the command, ", then /login" read as prose.
    public static func copyRemainder(_ action: ToolAction) -> String? {
        let command = copyText(action)
        guard action.display.count > command.count else { return nil }
        return String(action.display.dropFirst(command.count))
    }

    /// Who holds the control lock, as one line; nil when nobody does.
    public static func holderLine(_ holder: LockHolder?, now: Date) -> String? {
        guard let holder else { return nil }
        let head = holder.action == "tools run" ? BusyReason.install : ToolLock.agentBusy(nil).help
        let what = holder.action ?? "another action"
        guard let since = holder.since else { return "\(head): \(what)" }
        return "\(head): \(what), \(Ages.since(since, now: now))"
    }

    public static func derived(
        doctor: DoctorReport?, wm: WmStatus?, verdict: VersionVerdict = .same, cli: String
    ) -> [DerivedToolRow] {
        [hooks(doctor), agent(wm, verdict, cli: cli)]
    }

    private static func hooks(_ doctor: DoctorReport?) -> DerivedToolRow {
        let name = "Claude Code hooks"
        guard let check = doctor?.checks.first(where: { $0.id == "hooks" }) else {
            return DerivedToolRow(id: "hooks", name: name, value: nil, status: nil, action: .check)
        }
        // A detail that starts "Unknown:" is a check that could not run, not a pass.
        let unknown = check.detail?.hasPrefix("Unknown:") == true
        // Only a failing error check is red; a warning or note stays grey.
        let failing: ToolStatus = check.level == .error ? .missingRequired : .missingOptional
        let status: ToolStatus? = unknown ? nil : (check.ok ? .found : failing)
        return DerivedToolRow(
            id: "hooks", name: name, value: check.detail, status: status,
            action: check.ok || unknown ? nil : .repair
        )
    }

    private static func agent(_ wm: WmStatus?, _ verdict: VersionVerdict, cli: String) -> DerivedToolRow {
        let name = "\(cli) (the agent)"
        if case .agentOlder(_, preContract: true) = verdict {
            // No `wm status` to read the version from: older than the JSON commands, and the update.
            return DerivedToolRow(
                id: "wm", name: name, value: "older than \(ContractVersion.minAgent)", status: .missingOptional,
                action: .updateAgent
            )
        }
        guard let wm else {
            return DerivedToolRow(id: "wm", name: name, value: nil, status: nil, action: nil)
        }
        guard case .agentOlder = verdict else {
            return DerivedToolRow(id: "wm", name: name, value: wm.wmVersion, status: .found, action: nil)
        }
        return DerivedToolRow(
            id: "wm", name: name, value: wm.wmVersion, status: .missingOptional, action: .updateAgent
        )
    }
}
