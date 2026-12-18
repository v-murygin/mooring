import Foundation

/// The rules of the Agents tab: which agents have an on/off switch, the lists a switch or an edit
/// writes, and the Add Agent sheet's fields, checked as `wm config set custom_agents` checks them.
public enum CustomAgentEdit {
    /// The agents Mooring ships a profile for; a custom agent takes none of these names.
    public static let builtIn = ["claude", "codex", "hermes", "agy", "opencode"]
    /// Claude has no off switch.
    public static let alwaysOn = "claude"
    public static let labelMax = 40

    /// Whether an agent's row has a switch: not Claude, and installed (or added by the owner).
    public static func hasSwitch(agent: String, found: Bool) -> Bool {
        agent != alwaysOn && found
    }

    /// `disabled` with `agent` turned on or off, in the order it was.
    public static func switched(_ disabled: [String], agent: String, on: Bool) -> [String] {
        let without = disabled.filter { $0 != agent }
        return on ? without : without + [agent]
    }

    /// The list with `agent` in place of the entry of its name, or added at the end.
    public static func saving(_ agent: CustomAgent, in agents: [CustomAgent]) -> [CustomAgent] {
        guard let index = agents.firstIndex(where: { $0.name == agent.name }) else { return agents + [agent] }
        var next = agents
        next[index] = agent
        return next
    }

    public static func removing(_ name: String, from agents: [CustomAgent]) -> [CustomAgent] {
        agents.filter { $0.name != name }
    }

    // MARK: Arguments

    /// A line of arguments split as a shell splits it: spaces apart, quotes and backslashes keep
    /// a space in one argument. Nil for a quote left open.
    public static func split(_ line: String) -> [String]? {
        var out: [String] = []
        var current = ""
        var started = false
        var quote: Character?
        var escaped = false
        for char in line {
            if escaped {
                current.append(char)
                escaped = false
            } else if char == "\\" && quote != "'" {
                escaped = true
                started = true
            } else if let open = quote {
                if char == open { quote = nil } else { current.append(char) }
            } else if char == "'" || char == "\"" {
                quote = char
                started = true
            } else if char.isWhitespace {
                if started { out.append(current) }
                current = ""
                started = false
            } else {
                current.append(char)
                started = true
            }
        }
        if quote != nil || escaped { return nil }
        if started { out.append(current) }
        return out
    }

    /// The arguments as one line that `split` reads back the same.
    public static func join(_ args: [String]) -> String {
        args.map { arg in
            let plain = !arg.isEmpty && arg.allSatisfy { $0.isLetter || $0.isNumber || "-_./=:@,+%".contains($0) }
            return plain ? arg : "'" + arg.replacingOccurrences(of: "'", with: #"'\''"#) + "'"
        }.joined(separator: " ")
    }

    // MARK: The sheet

    /// The Add Agent and Edit sheet's fields as typed.
    public struct Draft: Equatable, Sendable {
        public var name: String
        public var label: String
        public var command: String
        public var arguments: String
        public var env: [EnvRow]

        public init(name: String = "", label: String = "", command: String = "", arguments: String = "",
                    env: [EnvRow] = []) {
            self.name = name
            self.label = label
            self.command = command
            self.arguments = arguments
            self.env = env
        }

        /// The fields of a saved agent, for Edit.
        public init(_ agent: CustomAgent) {
            self.init(
                name: agent.name, label: agent.label ?? "", command: agent.command, arguments: join(agent.args),
                env: agent.env.sorted { $0.key < $1.key }.map { EnvRow(name: $0.key, value: $0.value) }
            )
        }
    }

    public struct EnvRow: Equatable, Sendable, Identifiable {
        public let id: UUID
        public var name: String
        public var value: String

        public init(id: UUID = UUID(), name: String = "", value: String = "") {
            self.id = id
            self.name = name
            self.value = value
        }
    }

    /// What is wrong with the draft, one sentence each; `taken` are the names of the other custom
    /// agents (Edit leaves the agent's own out).
    public static func problems(_ draft: Draft, taken: [String]) -> [String] {
        var out: [String] = []
        let name = draft.name
        if name.range(of: #"^[a-z][a-z0-9-]{0,31}$"#, options: .regularExpression) == nil {
            out.append("The name is lowercase letters, digits and dashes, from a letter, up to 32.")
        } else if builtIn.contains(name) || taken.contains(name) {
            out.append("The name \(name) is taken.")
        }
        if trimmed(draft.label).count > labelMax {
            out.append("The label is at most \(labelMax) characters.")
        }
        if trimmed(draft.command).isEmpty {
            out.append("The command is required.")
        }
        if split(draft.arguments) == nil {
            out.append("A quote in the arguments is not closed.")
        }
        let names = draft.env.map(\.name).filter { !$0.isEmpty }
        if names.contains(where: { $0.range(of: #"^[A-Za-z_][A-Za-z0-9_]*$"#, options: .regularExpression) == nil }) {
            out.append("An environment name is letters, digits and underscores, not from a digit.")
        } else if Set(names).count != names.count {
            out.append("An environment name is listed twice.")
        }
        return out
    }

    /// The agent the draft saves, when it has no problem.
    public static func agent(_ draft: Draft, taken: [String]) -> CustomAgent? {
        guard problems(draft, taken: taken).isEmpty, let args = split(draft.arguments) else { return nil }
        let label = trimmed(draft.label).split(whereSeparator: \.isWhitespace).joined(separator: " ")
        let env = Dictionary(
            draft.env.filter { !$0.name.isEmpty }.map { ($0.name, $0.value) }, uniquingKeysWith: { _, last in last }
        )
        return CustomAgent(
            name: draft.name, label: label.isEmpty || label == draft.name ? nil : label,
            command: trimmed(draft.command), args: args, env: env
        )
    }

    /// The command and arguments as the row shows them.
    public static func commandLine(_ agent: CustomAgent) -> String {
        ([agent.command] + (agent.args.isEmpty ? [] : [join(agent.args)])).joined(separator: " ")
    }

    private static func trimmed(_ text: String) -> String {
        text.trimmingCharacters(in: .whitespacesAndNewlines)
    }
}
