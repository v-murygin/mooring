import Foundation

/// `wm tools --json`: discovery of the agent's tools, no installs.
public struct ToolsReport: Decodable, Sendable, Equatable {
    public let busy: LockHolder?
    public let tools: [ToolRow]
}

public struct ToolRow: Decodable, Sendable, Equatable {
    public let id: String
    public let name: String
    public let required: Bool
    public let found: Bool
    public let path: String?
    public let version: String?
    /// `native`, `brew`, `uv`, `script`, `system` or `unknown`.
    public let managedBy: String?
    public let actions: [ToolAction]
}

public enum ToolActionKind: String, Sendable {
    /// Through `wm tools run`.
    case run
    /// Through `wm tools prepare`.
    case check
    /// Never run: `display` is the line to copy.
    case copy
}

public struct ToolAction: Decodable, Sendable, Equatable {
    public let id: String
    public let label: String
    /// An action of a kind this app does not know is shown but never run.
    public let kind: ContractEnum<ToolActionKind>
    public let runnable: Bool
    /// The command exactly as shown to the owner.
    public let display: String
    /// The one URL the command fetches, when it fetches one itself.
    public let downloads: String?
    public let vendor: String?
    public let site: String?
    /// Why a disabled action cannot run.
    public let unavailable: String?
}

/// One line of `wm tools run <tool> <action> --json`.
public enum ToolRunEvent: Decodable, Sendable, Equatable {
    case start(tool: String, action: String, display: String, at: Date?)
    case line(String)
    case done(ToolRunDone)

    private enum CodingKeys: String, CodingKey {
        case t, tool, action, display, at, text
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        switch try container.decode(String.self, forKey: .t) {
        case "start":
            self = .start(
                tool: try container.decode(String.self, forKey: .tool),
                action: try container.decode(String.self, forKey: .action),
                display: try container.decode(String.self, forKey: .display),
                at: try container.decodeIfPresent(Date.self, forKey: .at)
            )
        case "line":
            self = .line(try container.decode(String.self, forKey: .text))
        case "done":
            self = .done(try ToolRunDone(from: decoder))
        case let kind:
            throw DecodingError.dataCorruptedError(
                forKey: .t, in: container, debugDescription: "unknown line kind \(kind)"
            )
        }
    }
}

public struct ToolRunDone: Decodable, Sendable, Equatable {
    public let ok: Bool
    /// The child's exit code, negative for a signal; nil when no child ran.
    public let exit: Int?
    public let seconds: Double?
    public let error: WmFailure?
    /// The tool discovered again after the run.
    public let tool: ToolRow?
}

/// `wm tools prepare cswap --json`: cswap read its accounts from this session.
public struct PreparedCswap: Decodable, Sendable, Equatable {
    public let accounts: Int
    public let active: Int?
    /// When the agent last read the accounts.
    public let agentReadAt: Date?
}
