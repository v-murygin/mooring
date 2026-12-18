import Foundation

/// How one `wm` call ended.
public enum WmOutcome: Equatable, Sendable {
    /// wm ran to its end: stdout and the exit code. For a JSON command stdout is one JSON
    /// object; for a stream it is the last line.
    case answer(Data, exit: Int32)
    /// `wm status` exited 2 with `usage:`: an agent from before the JSON commands.
    case preContract
    /// Another command exited 2 with `usage:`; the text is stderr.
    case usage(String)
    /// The app stopped it after this many seconds.
    case timedOut(Int)
    case notFound
    case launchFailed(String)
    case cancelled
    /// The output is not what the command answers: not JSON, or too much of it.
    case malformed(String)
    /// The app did not run the command; the text says why.
    case refused(String)

    /// The text the app shows when wm gave no answer.
    public var problem: String? {
        switch self {
        case .answer: nil
        case .preContract: "This agent is older than the app and has no JSON commands - update it from the panel's Watchdog section"
        case .usage(let text): "mooring did not accept the command: \(text.split(separator: "\n").first ?? "")"
        case .timedOut(let seconds): "mooring did not answer in \(seconds) s"
        case .notFound: "mooring was not found"
        case .launchFailed(let reason): "mooring could not start: \(reason)"
        case .cancelled: "Stopped by you"
        case .malformed(let reason): "mooring gave an answer the app cannot read: \(reason)"
        case .refused(let reason): reason
        }
    }

    /// The answer as `Value`, the failure it carries, or why there is neither.
    public func reply<Value: Decodable & Sendable>(_ type: Value.Type) -> WmReply<Value> {
        guard case .answer(let data, _) = self else { return .problem(self) }
        switch ContractDecoder.read(Envelope.self, from: data) {
        case .newer(let version):
            return .newerContract(version)
        case .unreadable(let reason):
            return .problem(.malformed(reason))
        case .value(let envelope):
            // A failing doctor report is `ok: false` without an `error`: it is still the report.
            if envelope.ok == false, let error = envelope.error {
                return .failed(error)
            }
        }
        switch ContractDecoder.read(Value.self, from: data) {
        case .value(let value): return .ok(value)
        case .newer(let version): return .newerContract(version)
        case .unreadable(let reason): return .problem(.malformed(reason))
        }
    }
}

/// The fields every answer has.
private struct Envelope: Decodable {
    let ok: Bool?
    let error: WmFailure?
}

public enum WmReply<Value: Sendable>: Sendable {
    case ok(Value)
    case failed(WmFailure)
    /// The answer's `"v"` is above the version this app reads.
    case newerContract(Int)
    /// No answer this app can use.
    case problem(WmOutcome)

    /// The failure's message, or why there is no answer; nil for an answer.
    public var message: String? {
        switch self {
        case .ok: nil
        case .failed(let failure): failure.message
        case .newerContract: VersionCheck.newerAgentMessage
        case .problem(let outcome): outcome.problem
        }
    }
}

extension WmReply: Equatable where Value: Equatable {}

/// What a streaming call yields, in order, ending with exactly one `end`.
public enum WmStreamItem: Equatable, Sendable {
    case event(ToolRunEvent)
    /// A line of `wm join`.
    case join(JoinEvent)
    /// A line that is not an event: text for the owner.
    case text(String)
    case end(WmOutcome)
}
