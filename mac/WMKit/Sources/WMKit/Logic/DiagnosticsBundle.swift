import Darwin
import Foundation

/// One `wm` answer in the diagnostics: its JSON, or why there is none.
public enum DiagnosticsPart: Equatable, Sendable {
    case answer(Data)
    case problem(String)

    init(_ outcome: WmOutcome) {
        if case .answer(let data, _) = outcome {
            self = .answer(data)
        } else {
            self = .problem(outcome.problem ?? "No answer")
        }
    }
}

/// The text "Copy diagnostics" puts on the clipboard. It carries no account email, no token
/// and nothing from the file that holds the pairing.
public enum DiagnosticsBundle {
    public static let logLines = 200
    static let removed = "(removed)"
    static let credentialsName = "credentials" + ".json"

    public static func make(
        app: String,
        macOS: String,
        model: String,
        status: DiagnosticsPart,
        doctor: DiagnosticsPart,
        tools: DiagnosticsPart,
        agentLog: [String],
        watchdogLog: [String]
    ) -> String {
        var text = """
            App: \(app)
            macOS: \(macOS)
            Model: \(model)

            """
        text += section("mooring status --json", json(status, scrub: true))
        text += section("mooring doctor --json", json(doctor, scrub: false))
        text += section("mooring tools --json", json(tools, scrub: false))
        text += section("agent.log (last \(logLines) lines)", lines(agentLog))
        text += section("workflow-murygin-watchdog.err.log (last \(logLines) lines)", lines(watchdogLog))
        return redactEmails(text)
    }

    /// Every `accounts` list keeps only `number`, `alias` and `active` of a cswap account and
    /// `agent`, `id`, `active` and `signed_in` of an agent's account, never its label, which may be
    /// an email; no `email` key is left at any level.
    public static func scrubAccounts(_ statusJSON: Data) -> Data {
        guard let object = try? JSONSerialization.jsonObject(with: statusJSON) else { return Data() }
        let scrubbed = scrub(object, accounts: true)
        return (try? JSONSerialization.data(withJSONObject: scrubbed, options: [.sortedKeys])) ?? Data()
    }

    /// The Mac's model identifier, such as `Mac16,5`.
    public static func macModel() -> String {
        var size = 0
        guard sysctlbyname("hw.model", nil, &size, nil, 0) == 0, size > 0 else { return "unknown" }
        var bytes = [CChar](repeating: 0, count: size)
        guard sysctlbyname("hw.model", &bytes, &size, nil, 0) == 0 else { return "unknown" }
        return String(decoding: bytes.prefix { $0 != 0 }.map { UInt8(bitPattern: $0) }, as: UTF8.self)
    }

    private static func section(_ heading: String, _ body: String) -> String {
        "\n== \(heading)\n\(body)\n"
    }

    private static func lines(_ lines: [String]) -> String {
        lines.suffix(logLines).map { dropTokens(dropCredentials($0)) }.joined(separator: "\n")
    }

    /// The agent never logs its token; should a line ever carry one, its value goes.
    private static func dropTokens(_ text: String) -> String {
        text.replacingOccurrences(
            of: #"(?i)(bearer\s+|token["']?\s*[=:]\s*["']?)[^\s"',]+"#,
            with: "$1" + removed,
            options: .regularExpression
        )
    }

    private static func json(_ part: DiagnosticsPart, scrub accounts: Bool) -> String {
        switch part {
        case .problem(let reason):
            return reason
        case .answer(let data):
            guard let object = try? JSONSerialization.jsonObject(with: data) else {
                return "(not JSON, \(data.count) bytes)"
            }
            let scrubbed = scrub(object, accounts: accounts)
            let options: JSONSerialization.WritingOptions = [.prettyPrinted, .sortedKeys, .withoutEscapingSlashes]
            guard let pretty = try? JSONSerialization.data(withJSONObject: scrubbed, options: options) else {
                return "(not JSON, \(data.count) bytes)"
            }
            return String(decoding: pretty, as: UTF8.self)
        }
    }

    private static let accountKeys: Set<String> = ["number", "alias", "active", "agent", "id", "signed_in"]

    /// Drops `email` and every key that names a token, and any text naming the pairing file.
    private static func scrub(_ value: Any, accounts: Bool) -> Any {
        switch value {
        case let object as [String: Any]:
            var result: [String: Any] = [:]
            for (key, inner) in object {
                let lower = key.lowercased()
                if lower == "email" || lower.contains("token") { continue }
                if accounts, key == "accounts", let list = inner as? [[String: Any]] {
                    result[key] = list.map { account in
                        account.filter { accountKeys.contains($0.key) }
                    }
                } else {
                    result[key] = scrub(inner, accounts: accounts)
                }
            }
            return result
        case let list as [Any]:
            return list.map { scrub($0, accounts: accounts) }
        case let text as String:
            return dropCredentials(text)
        default:
            return value
        }
    }

    private static func dropCredentials(_ text: String) -> String {
        text.contains(credentialsName) ? removed : text
    }

    private static func redactEmails(_ text: String) -> String {
        text.replacingOccurrences(
            of: #"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"#,
            with: "(email)",
            options: .regularExpression
        )
    }
}

extension DiagnosticsBundle {
    /// Runs `wm status`, `wm doctor` and `wm tools` and reads the two logs, for the preview.
    @MainActor
    public static func collect(status: StatusStore, logs: LogStore, app: String) async -> String {
        let client = status.wmClient()
        async let statusOutcome = client?.run(.status, fresh: true) ?? .notFound
        async let doctorOutcome = client?.run(.doctor) ?? .notFound
        async let toolsOutcome = client?.run(.tools) ?? .notFound
        async let agentLog = LogStore.lastLines(logs.url(.agent), count: logLines)
        async let watchdogLog = LogStore.lastLines(logs.url(.watchdogErr), count: logLines)
        let parts = await (statusOutcome, doctorOutcome, toolsOutcome)
        return make(
            app: app,
            macOS: ProcessInfo.processInfo.operatingSystemVersionString,
            model: macModel(),
            status: DiagnosticsPart(parts.0),
            doctor: DiagnosticsPart(parts.1),
            tools: DiagnosticsPart(parts.2),
            agentLog: await agentLog,
            watchdogLog: await watchdogLog
        )
    }
}
