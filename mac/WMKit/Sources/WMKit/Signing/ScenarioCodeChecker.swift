import Foundation

/// A fixture's code check: every check answers from `<scenario>/answers/codecheck.txt`, which holds
/// `pass` or `fail <reason>`. Without the file every check fails, as a Debug build's own does.
public struct ScenarioCodeChecker: CodeChecking {
    public let scenario: URL

    public init(scenario: URL) {
        self.scenario = scenario
    }

    public func check(_ url: URL, requirement: String) -> CodeCheckResult {
        let file = scenario.appending(path: "answers/codecheck.txt")
        guard let text = try? String(contentsOf: file, encoding: .utf8) else {
            return .fail("no answer in answers/codecheck.txt")
        }
        let answer = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if answer == "pass" { return .pass }
        let reason = answer.hasPrefix("fail") ? answer.dropFirst(4) : Substring(answer)
        return .fail(reason.trimmingCharacters(in: .whitespaces))
    }
}
