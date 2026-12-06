/// `wm config get --json`.
public struct ConfigAnswer: Decodable, Sendable, Equatable {
    public let path: String
    public let exists: Bool
    public let config: Values

    public struct Values: Decodable, Sendable, Equatable {
        /// As set; empty means the home folder.
        public let roots: [String]
        /// What the agent uses.
        public let rootsEffective: [String]
        public let forbiddenModes: [String]
        /// Whether a Claude session keeps `ANTHROPIC_API_KEY` from the agent's environment.
        public let claudeApiKey: Bool
        /// The Codex accounts, one `CODEX_HOME` folder each; the first is the default.
        public let codexHomes: [String]
        public let keepAwake: KeepAwakeSettings
    }
}

public struct KeepAwakeSettings: Decodable, Sendable, Equatable {
    public let when: ContractEnum<KeepAwakeWhen>
    public let power: ContractEnum<KeepAwakePower>
    public let display: ContractEnum<KeepAwakeDisplay>
    /// Remote access; nil from an agent before it.
    public let lid: ContractEnum<KeepAwakeWhen>?
    public let batteryFloor: ContractEnum<RemoteBatteryFloor>?

    public init(
        when: KeepAwakeWhen, power: KeepAwakePower, display: KeepAwakeDisplay,
        lid: KeepAwakeWhen? = nil, batteryFloor: RemoteBatteryFloor? = nil
    ) {
        self.when = .known(when)
        self.power = .known(power)
        self.display = .known(display)
        self.lid = lid.map { .known($0) }
        self.batteryFloor = batteryFloor.map { .known($0) }
    }
}

/// `wm config set <key> <json> --json`.
public struct ConfigSetAnswer: Decodable, Sendable, Equatable {
    public let key: String
    public let value: Value
    public let applies: ContractEnum<Applies>
    /// For example the note on a root inside a folder macOS protects.
    public let warnings: [String]

    public enum Value: Decodable, Sendable, Equatable {
        case list([String])
        case text(String)
        /// A value of a kind a newer agent may set.
        case other

        public init(from decoder: Decoder) throws {
            let container = try decoder.singleValueContainer()
            if let list = try? container.decode([String].self) {
                self = .list(list)
            } else if let text = try? container.decode(String.self) {
                self = .text(text)
            } else {
                self = .other
            }
        }
    }

    public enum Applies: String, Sendable {
        /// The agent uses it after a restart.
        case restart
        /// The agent reads it within a few seconds.
        case live
    }
}
