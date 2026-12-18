import Foundation
import ServiceManagement

/// Whether the owner switched Mooring off in System Settings > General > Login Items & Extensions.
public protocol LoginItemsStatusReading: Sendable {
    /// True only while macOS holds the agent's LaunchAgent for the owner's approval.
    func agentBlocked(plist: URL) -> Bool
}

public enum LoginItemsStatus {
    public static let agentLabel = "com.murygin.workflow-murygin.agent"

    /// launchctl keeps no trace of the switch (both jobs are booted out, `print-disabled` still says
    /// enabled, `bootstrap` still works); ServiceManagement is the one reader of it.
    public static func blocks(_ status: SMAppService.Status) -> Bool {
        status == .requiresApproval
    }

    /// A fixture's word for a status: the case's own name.
    public static func status(named word: String) -> SMAppService.Status? {
        switch word {
        case "enabled": .enabled
        case "requiresApproval": .requiresApproval
        case "notRegistered": .notRegistered
        case "notFound": .notFound
        default: nil
        }
    }

    /// `~/Library/LaunchAgents/<label>.plist`; a label that is not a plain name is not used.
    public static func agentPlist(home: URL, label: String?) -> URL {
        let name = label.flatMap { $0.isEmpty || $0.contains("/") || $0.hasPrefix(".") ? nil : $0 } ?? agentLabel
        return home.appending(path: "Library/LaunchAgents/\(name).plist", directoryHint: .notDirectory)
    }
}

public struct LegacyPlistStatusReader: LoginItemsStatusReading {
    public init() {}

    public func agentBlocked(plist: URL) -> Bool {
        LoginItemsStatus.blocks(SMAppService.statusForLegacyPlist(at: plist))
    }
}

/// A fixture's Login Items switch: `<scenario>/answers/loginitems.txt` holds `enabled`,
/// `requiresApproval`, `notRegistered` or `notFound`, read on every call; without the file it is on.
public struct ScenarioLoginItemsStatus: LoginItemsStatusReading {
    public let answerFile: URL

    public init(answerFile: URL) {
        self.answerFile = answerFile
    }

    public func agentBlocked(plist: URL) -> Bool {
        guard let text = try? String(contentsOf: answerFile, encoding: .utf8) else { return false }
        let word = text.trimmingCharacters(in: .whitespacesAndNewlines)
        return LoginItemsStatus.blocks(LoginItemsStatus.status(named: word) ?? .enabled)
    }
}
