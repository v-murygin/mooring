import Foundation

/// The agent rows whose runs show their progress in place.
public enum AgentRun: Hashable, Sendable {
    case repair
    case useBuiltIn
    case installWatchdog
    case updateAgent
    case loginItems
}

/// The row that started a run, where its progress shows.
public enum RunKey: Hashable, Sendable {
    case tool(id: String, action: String)
    case agent(AgentRun)
    case connection
}

/// How a run ended, as its row says it.
public enum RunEnd: Equatable, Sendable {
    case done
    case failed(exit: Int?)
    /// The owner pressed Stop.
    case stopped
    /// Nothing ran: another action held the agent, or the agent cannot take the command.
    case refused
}

/// One run as its row shows it: the output so far, how long it has run, how it ended.
public struct RunProgress: Equatable, Sendable {
    public static let keptLines = 200

    public let title: String
    public let command: WmCommand
    public let startedAt: Date
    /// The command line the start event named; only a tool run has one.
    public private(set) var display: String?
    /// The last lines of output, oldest first.
    public private(set) var lines: [String] = []
    public private(set) var endedAt: Date?
    public private(set) var result: RunResult?

    public init(title: String, command: WmCommand, startedAt: Date) {
        self.title = title
        self.command = command
        self.startedAt = startedAt
    }

    public var isRunning: Bool { result == nil }

    /// The newest line with something on it.
    public var lastLine: String? {
        lines.last { !$0.trimmingCharacters(in: .whitespaces).isEmpty }
    }

    /// What a running row says: the newest output line, else what runs.
    public var runningLine: String { lastLine ?? title }

    /// The time from the start to the end, or to `now` while it runs.
    public func elapsed(now: Date) -> Duration {
        .seconds(max(0, (endedAt ?? now).timeIntervalSince(startedAt)).rounded(.down))
    }

    public var end: RunEnd? {
        guard let result else { return nil }
        if result.refused { return .refused }
        if result.ok { return .done }
        return result.stopped ? .stopped : .failed(exit: result.exit)
    }

    public var resultLine: String? {
        guard let result else { return nil }
        switch end {
        case .stopped?: return "Stopped"
        case .refused?: return result.message ?? result.line
        default: return result.line
        }
    }

    /// The output as Show Output lists it: the command line, the kept lines, then the result.
    public var transcript: [String] {
        (display.map { ["$ " + $0] } ?? []) + lines + (resultLine.map { [$0] } ?? [])
    }

    mutating func started(display: String) {
        self.display = display
    }

    mutating func append(_ line: String) {
        lines.append(line)
        if lines.count > Self.keptLines {
            lines.removeFirst(lines.count - Self.keptLines)
        }
    }

    mutating func finish(_ result: RunResult, at date: Date) {
        self.result = result
        endedAt = date
    }
}
