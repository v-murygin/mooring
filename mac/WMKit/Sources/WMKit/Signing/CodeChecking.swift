import Foundation

public enum CodeCheckResult: Equatable, Sendable {
    case pass
    case fail(String)
}

/// Checks the code signature of a file or bundle against a requirement.
public protocol CodeChecking: Sendable {
    func check(_ url: URL, requirement: String) -> CodeCheckResult
}
