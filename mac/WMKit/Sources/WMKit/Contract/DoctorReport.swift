/// `wm doctor --json`: the Troubleshooting list as checks. `ok` is false when an `error`
/// check fails.
public struct DoctorReport: Decodable, Sendable, Equatable {
    public let ok: Bool
    public let checks: [DoctorCheck]
}

public enum DoctorSeverity: String, Sendable {
    case error
    case warn
    case info
}

public struct DoctorCheck: Decodable, Sendable, Equatable {
    public let id: String
    public let ok: Bool
    public let severity: ContractEnum<DoctorSeverity>
    public let title: String
    public let detail: String?
    /// nil when there is nothing to do, or when the fix is of a kind this app does not know.
    public let fix: DoctorFix?

    /// The severity to show and count; a severity this app does not know reads as info.
    public var level: DoctorSeverity {
        severity.value ?? .info
    }

    private enum CodingKeys: String, CodingKey {
        case id, ok, severity, title, detail, fix
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        id = try container.decode(String.self, forKey: .id)
        ok = try container.decode(Bool.self, forKey: .ok)
        severity = try container.decode(ContractEnum<DoctorSeverity>.self, forKey: .severity)
        title = try container.decode(String.self, forKey: .title)
        detail = try container.decodeIfPresent(String.self, forKey: .detail)
        // A fix of a newer kind shows no button rather than hiding the report.
        fix = try? container.decodeIfPresent(DoctorFix.self, forKey: .fix)
    }
}

public enum DoctorFix: Decodable, Sendable, Equatable {
    /// A button: `start`, `restart`, `repair`, `install_watchdog`, `pair`, `tool:<id>`,
    /// `tool:<id>:update`, `signin:<agent>:<id>` or `open_settings:<tab>` or `open_settings:agents:<id>`.
    case action(id: String, label: String)
    case copy(text: String, label: String)
    case info(text: String)

    private enum CodingKeys: String, CodingKey {
        case kind, action, label, text
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        switch try container.decode(String.self, forKey: .kind) {
        case "action":
            self = .action(
                id: try container.decode(String.self, forKey: .action),
                label: try container.decode(String.self, forKey: .label)
            )
        case "copy":
            self = .copy(
                text: try container.decode(String.self, forKey: .text),
                label: try container.decode(String.self, forKey: .label)
            )
        case "info":
            self = .info(text: try container.decode(String.self, forKey: .text))
        case let kind:
            throw DecodingError.dataCorruptedError(
                forKey: .kind, in: container, debugDescription: "unknown fix kind \(kind)"
            )
        }
    }
}
