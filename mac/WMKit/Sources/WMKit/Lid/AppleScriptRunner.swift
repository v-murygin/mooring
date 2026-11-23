import Foundation

/// Runs a script in this process with `NSAppleScript`, off the main actor, after `activate`
/// has brought the app forward so the system prompt appears in front.
public struct AppleScriptRunner: AdminScriptRunning {
    private let activate: @MainActor @Sendable () -> Void

    public init(activate: @escaping @MainActor @Sendable () -> Void) {
        self.activate = activate
    }

    public func run(_ source: String) async -> AdminScriptResult {
        await activate()
        return await Task.detached { Self.execute(source) }.value
    }

    /// The prompt's Cancel is error -128.
    private static let userCancelled = -128

    private static func execute(_ source: String) -> AdminScriptResult {
        guard let script = NSAppleScript(source: source) else {
            return .failed("The script could not be compiled.")
        }
        var info: NSDictionary?
        let descriptor = script.executeAndReturnError(&info)
        guard let info else { return .done(descriptor.stringValue ?? "") }
        if (info[NSAppleScript.errorNumber] as? Int) == userCancelled { return .cancelled }
        return .failed(info[NSAppleScript.errorMessage] as? String ?? "Unknown error")
    }
}
