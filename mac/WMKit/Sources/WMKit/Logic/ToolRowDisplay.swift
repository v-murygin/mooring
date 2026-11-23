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

/// What a full tool row shows below its name, and which control sits at its end.
public enum ToolRowState: Equatable, Sendable {
    /// Found and the newest version is not above it.
    case upToDate
    /// Found and a newer version exists; the line may end in why it cannot be installed from here.
    case updateAvailable(line: String, accessibility: String)
    /// Found, and the check for a newer version failed; `help` is the agent's reason.
    case checkFailed(help: String?)
    /// Found, with no verdict: the agent is from before the checks, or never checked.
    case unchecked
    case notInstalled(line: String)
    /// A run is on its way; `verb` reads "Updating" and `line` is its newest output line, else what runs (`isOutput` tells which).
    case running(verb: String, line: String, isOutput: Bool)
    case finished(line: String, end: RunEnd)
}

public enum ToolRowDisplay {
    public static let notChecked = "Not checked yet"
    public static let sessionsLiveHelp =
        "Update tmux when no session runs: the running tmux server keeps its old version, "
        + "and a newer client may not reach it"
    public static let checkNow = "Check Now"
    public static let checkFailed = "Could not check for updates"
    public static let updatesUnsupported = "Update the agent to see which tools have updates"

    public static func status(_ tool: ToolRow) -> ToolStatus {
        if tool.found { return .found }
        return tool.required ? .missingRequired : .missingOptional
    }

    /// `lock` is set while another action runs: every button waits. tmux's update also waits while
    /// a session runs: a newer client may not reach the old server.
    public static func button(
        _ action: ToolAction, tool: String, lock: ToolLock?, sessionsLive: Int
    ) -> ToolButton {
        let button = button(action, lock: lock)
        guard button.enabled, tool == "tmux", action.id == "update", sessionsLive > 0 else { return button }
        return ToolButton(title: button.title, enabled: false, help: sessionsLiveHelp)
    }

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

    // MARK: States

    /// The row's state; a run of this tool, on its way or ended, shows in place of the verdict.
    public static func state(
        _ row: ToolRow, progress: RunProgress?, versionBefore: String? = nil
    ) -> ToolRowState {
        if let progress { return runState(row, progress, versionBefore: versionBefore) }
        guard row.found else {
            let line = unavailableLine(row) ?? (row.required ? "Required by the agent" : "Not installed")
            return .notInstalled(line: line)
        }
        switch row.update {
        case .current?:
            return .upToDate
        case .available?:
            guard let line = updateLine(row) else { return .checkFailed(help: nil) }
            guard let reason = blockedUpdateReason(row) else {
                return .updateAvailable(line: line.text, accessibility: line.accessibility)
            }
            return .updateAvailable(
                line: line.text + " - " + reason, accessibility: line.accessibility + ", " + reason
            )
        case .unknown?:
            return .checkFailed(help: row.latest?.error?.message)
        case nil:
            return .unchecked
        }
    }

    /// "Update available: 2.1.330 → 2.1.341" and the way VoiceOver reads it.
    public static func updateLine(_ row: ToolRow) -> (text: String, accessibility: String)? {
        guard row.update == .available, let latest = row.latest?.version else { return nil }
        guard let installed = row.version else {
            return ("Update available: \(latest)", "Update available, version \(latest)")
        }
        return (
            "Update available: \(installed) → \(latest)",
            "Update available, version \(installed) to \(latest)"
        )
    }

    /// Why an available update cannot run from here; nil when it can, or when no reason is given.
    private static func blockedUpdateReason(_ row: ToolRow) -> String? {
        guard let update = row.actions.first(where: { $0.id == "update" }) else { return nil }
        return update.runnable ? nil : update.unavailable
    }

    /// The buttons at the end of a row. A found tool with a verdict offers Update only when a newer
    /// version exists and the agent can run it; copy lines are not buttons.
    public static func actions(_ row: ToolRow) -> [ToolAction] {
        row.actions.filter { action in
            guard action.kind.value != .copy else { return false }
            guard row.found, action.id == "update", let update = row.update else { return true }
            return update == .available && action.runnable
        }
    }

    private static func runState(
        _ row: ToolRow, _ progress: RunProgress, versionBefore: String?
    ) -> ToolRowState {
        let action = if case .toolsRun(_, let id) = progress.command { id } else { "" }
        let name = action == "install" ? "Install" : action == "update" ? "Update" : nil
        guard let end = progress.end else {
            let verb = name.map { $0 == "Install" ? "Installing" : "Updating" } ?? "Running"
            return .running(verb: verb, line: progress.runningLine, isOutput: progress.lastLine != nil)
        }
        let line: String
        switch end {
        case .done:
            // The version is the new one only once the scan after the run has replaced the row.
            let version = row.version.flatMap { $0 == versionBefore ? nil : $0 }
            switch name {
            case "Update"?: line = version.map { "Updated to \($0)" } ?? "Updated"
            case "Install"?: line = version.map { "Installed \($0)" } ?? "Installed"
            default: line = "Finished"
            }
        case .failed(let exit):
            line = exit.map { "\(name ?? "Run") failed (exit \($0))" } ?? progress.resultLine ?? "\(name ?? "Run") failed"
        case .stopped:
            line = "Stopped"
        case .refused:
            line = progress.resultLine ?? "Refused"
        }
        return .finished(line: line, end: end)
    }

    // MARK: Compact rows and the footer

    /// A found tool the app never updates: part of macOS, or Homebrew, which updates itself.
    public static func isCompact(_ row: ToolRow) -> Bool {
        row.found && (row.managedBy == "system" || row.id == "brew")
    }

    public static func compactNote(_ row: ToolRow) -> String? {
        guard isCompact(row) else { return nil }
        return row.id == "brew"
            ? "Updates itself when it installs or upgrades"
            : "Part of macOS - updates with Software Update"
    }

    /// The tab's footer line.
    public static func updatesFooter(
        checkedAt: Date?, supported: Bool, locale: Locale = .current, timeZone: TimeZone = .current
    ) -> String {
        guard supported else { return updatesUnsupported }
        guard let checkedAt else { return "Not checked for updates yet" }
        var style = Date.FormatStyle(date: .omitted, time: .shortened, locale: locale, timeZone: timeZone)
        style.locale = locale
        return "Checked for updates at " + checkedAt.formatted(style)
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
            // No `wm status` to read the version from, and no `wm ctl update` to offer.
            return DerivedToolRow(
                id: "wm", name: name, value: "older than \(ContractVersion.minAgent)", status: .missingOptional,
                action: nil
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
