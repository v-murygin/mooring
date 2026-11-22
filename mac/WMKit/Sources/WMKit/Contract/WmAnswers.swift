/// `wm ctl start|stop|restart|update <tag> --json`.
public struct CtlAnswer: Decodable, Sendable, Equatable {
    public let action: String
    /// The full step log.
    public let detail: String
}

/// `wm pair <code> --server <url> --json`.
public struct PairAnswer: Decodable, Sendable, Equatable {
    public let machineId: Int
    public let server: String
    public let replacedMachineId: Int?
}

/// `wm accounts switch <number> --json`.
public struct AccountsSwitchAnswer: Decodable, Sendable, Equatable {
    public let account: Int
    /// False when the account was already the active one.
    public let changed: Bool

    public init(account: Int, changed: Bool) {
        self.account = account
        self.changed = changed
    }
}

/// `wm machine rename <name> --json`.
public struct MachineRenameAnswer: Decodable, Sendable, Equatable {
    public let machineId: Int
    /// The name as core saved it.
    public let name: String

    public init(machineId: Int, name: String) {
        self.machineId = machineId
        self.name = name
    }
}

/// The `error` of an `ok: false` answer. The app shows `message` verbatim; `code` picks
/// the buttons.
public struct WmFailure: Decodable, Sendable, Equatable {
    public let code: String
    public let message: String

    public init(code: String, message: String) {
        self.code = code
        self.message = message
    }
}
