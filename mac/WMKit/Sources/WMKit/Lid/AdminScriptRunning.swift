/// How an administrator script ended. A success says nothing about the setting: that is
/// judged only by reading it again.
public enum AdminScriptResult: Sendable, Equatable {
    /// The script ran; its output, usually empty.
    case done(String)
    /// The owner pressed Cancel in the system prompt.
    case cancelled
    case failed(String)
}

/// Runs one of the `RemoteAccessScripts`. Tests and fixtures answer instead of running AppleScript.
public protocol AdminScriptRunning: Sendable {
    func run(_ source: String) async -> AdminScriptResult
}
