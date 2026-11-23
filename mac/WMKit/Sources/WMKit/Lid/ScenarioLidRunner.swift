import Foundation

/// A fixture's stand-in for the admin prompt: answers from a file, `ok`, `cancel` or
/// `error <text>`; a missing file is `ok`. It never runs AppleScript.
public struct ScenarioLidRunner: AdminScriptRunning {
    private let answerFile: URL

    public init(answerFile: URL) {
        self.answerFile = answerFile
    }

    public func run(_ source: String) async -> AdminScriptResult {
        let answer = (try? String(contentsOf: answerFile, encoding: .utf8))?
            .trimmingCharacters(in: .whitespacesAndNewlines) ?? "ok"
        if answer == "cancel" { return .cancelled }
        if answer.hasPrefix("error") {
            return .failed(String(answer.dropFirst("error".count)).trimmingCharacters(in: .whitespaces))
        }
        return .done("")
    }
}
