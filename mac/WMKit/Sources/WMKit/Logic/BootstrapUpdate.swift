import Foundation

/// Why the update of an agent without the JSON commands cannot be prepared.
public struct BootstrapProblem: Error, Equatable, Sendable {
    public let message: String

    public init(_ message: String) {
        self.message = message
    }
}

/// The install line for an agent from before the JSON commands, and where it downloads from.
public struct BootstrapPlan: Equatable, Sendable {
    public let command: String
    /// The repository the install fetches, without the tag.
    public let downloads: String
}

/// The update of an agent from before the JSON commands (0.4.x), which has no `wm ctl update`:
/// the app reads uv's receipt itself and runs the install line the owner confirmed.
public enum BootstrapUpdate {
    static let receiptPath = "workflow-murygin/uv-receipt.toml"

    /// `uv tool install --force '<source with the tag>' && wm install --watchdog`.
    public static func command(source: String, version: SemVer) -> String {
        let tagged = source.replacingOccurrences(of: "{tag}", with: version.tag)
        let quoted = "'" + tagged.replacingOccurrences(of: "'", with: #"'\''"#) + "'"
        return "uv tool install --force \(quoted) && wm install --watchdog"
    }

    /// The command for `version`, from the receipt found through `uv tool dir`.
    @MainActor
    public static func prepare(
        status: StatusStore,
        version: SemVer,
        read: @Sendable (URL) -> String? = { try? String(contentsOf: $0, encoding: .utf8) }
    ) async -> Result<BootstrapPlan, BootstrapProblem> {
        let prefix = "Cannot find the install source: "
        guard let client = status.wmClient() else {
            return .failure(BootstrapProblem(prefix + (WmOutcome.notFound.problem ?? "")))
        }
        let outcome = await client.run(.shell(script: "uv tool dir"))
        guard case .answer(let data, let exit) = outcome else {
            return .failure(BootstrapProblem(prefix + "uv tool dir: " + (outcome.problem ?? "")))
        }
        let lines = String(decoding: data, as: UTF8.self)
            .split(whereSeparator: \.isNewline)
            .map { $0.trimmingCharacters(in: .whitespaces) }
            .filter { !$0.isEmpty }
        guard exit == 0, let folder = lines.last else {
            let said = lines.last.map { ": " + $0 } ?? ""
            return .failure(BootstrapProblem(prefix + "uv tool dir failed (exit \(exit))" + said))
        }
        let receipt = URL(fileURLWithPath: folder, isDirectory: true).appending(path: receiptPath)
        guard let text = read(receipt), let source = ReceiptParser.installSource(receipt: text) else {
            return .failure(BootstrapProblem(prefix + "no git requirement in \(receipt.path)"))
        }
        let repository = source.dropFirst("git+".count)
        let downloads = repository.range(of: "@{tag}").map { String(repository[..<$0.lowerBound]) }
        return .success(BootstrapPlan(
            command: command(source: source, version: version), downloads: downloads ?? String(repository)
        ))
    }
}
