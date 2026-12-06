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
        /// The agents turned off on this Mac: no new session of them starts. Never `claude`.
        public let disabledAgents: [String]
        /// The ACP agents the owner added on this Mac.
        public let customAgents: [CustomAgent]
        /// Entries of `custom_agents` in the file that the agent skipped, with why.
        public let skippedAgents: [SkippedAgent]
        public let keepAwake: KeepAwakeSettings
    }
}

/// One entry of `custom_agents`: an agent that speaks ACP, run on this Mac as `command args`
/// with `env` set. What `wm config set custom_agents` takes back, too.
public struct CustomAgent: Codable, Sendable, Equatable, Identifiable {
    public let name: String
    /// Shown instead of the name; nil when it is the name.
    public let label: String?
    public let command: String
    public let args: [String]
    public let env: [String: String]

    public var id: String { name }
    public var shownName: String { label ?? name }

    public init(name: String, label: String?, command: String, args: [String], env: [String: String]) {
        self.name = name
        self.label = label
        self.command = command
        self.args = args
        self.env = env
    }

    public init(from decoder: Decoder) throws {
        let container = try decoder.container(keyedBy: CodingKeys.self)
        name = try container.decode(String.self, forKey: .name)
        label = try container.decodeIfPresent(String.self, forKey: .label)
        command = try container.decode(String.self, forKey: .command)
        args = try container.decodeIfPresent([String].self, forKey: .args) ?? []
        env = try container.decodeIfPresent([String: String].self, forKey: .env) ?? [:]
    }

    /// Written as `config.toml` keeps it: no label equal to the name, no empty args or env.
    public func encode(to encoder: Encoder) throws {
        var container = encoder.container(keyedBy: CodingKeys.self)
        try container.encode(name, forKey: .name)
        if let label, label != name { try container.encode(label, forKey: .label) }
        try container.encode(command, forKey: .command)
        if !args.isEmpty { try container.encode(args, forKey: .args) }
        if !env.isEmpty { try container.encode(env, forKey: .env) }
    }

    private enum CodingKeys: String, CodingKey {
        case name, label, command, args, env
    }
}

public struct SkippedAgent: Decodable, Sendable, Equatable {
    /// The entry's name, or `#n` (its place in the list) when it has none.
    public let name: String
    public let reason: String

    public init(name: String, reason: String) {
        self.name = name
        self.reason = reason
    }
}

/// `wm agents check --json -- <command>`: whether a command answers as an ACP agent.
public struct AgentsCheckAnswer: Decodable, Sendable, Equatable {
    public let works: Bool
    public let version: String?
    public let signedIn: Bool?
    /// The labels of the models it offers.
    public let models: [String]
    public let modes: [String]
    /// A sentence for the owner when it does not work or asks to sign in first.
    public let error: String?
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
