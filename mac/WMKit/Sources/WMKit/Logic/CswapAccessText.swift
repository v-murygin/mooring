import Foundation

/// How the cswap access check ended, as `wm tools prepare cswap` answers it.
public enum CswapCheck: Equatable, Sendable {
    case reads(accounts: Int, agentReadAt: Date?)
    /// `code` is wm's error code; `message` is shown as it is.
    case failed(code: String?, message: String)
    /// Nothing ran: the agent is older or newer than the app; the text says so.
    case refused(String)
}

/// The words of the cswap access check, the same wherever the check shows.
public enum CswapAccessText {
    public static let checking = "Checking cswap access"
    public static let waitingForKeychain = "If macOS asks for Keychain access, choose Always Allow."
    public static let alwaysAllow =
        "If macOS asked for Keychain access, choose Always Allow and run the check again."
    /// wm's code when the app is not running in the console session.
    static let notConsole = "not_console"

    /// The lines under the button once the check has ended.
    public static func lines(_ check: CswapCheck, now: Date) -> [String] {
        switch check {
        case .reads(let accounts, let agentReadAt):
            let count = accounts == 1 ? "1 account" : "\(accounts) accounts"
            let agent = agentReadAt.map { "The agent: last read " + Ages.ago($0, now: now) }
                ?? "The agent: has not read the accounts yet"
            return ["This app: read \(count)", agent]
        case .failed(let code, let message):
            return code == notConsole ? [message] : [message, alwaysAllow]
        case .refused(let message):
            return [message]
        }
    }

    public static func isFailure(_ check: CswapCheck) -> Bool {
        switch check {
        case .reads: false
        case .failed, .refused: true
        }
    }
}
