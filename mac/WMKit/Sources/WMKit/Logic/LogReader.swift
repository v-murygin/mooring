import Darwin
import Foundation

public enum LogLevel: Int, Comparable, Sendable {
    case debug
    case info
    case warning
    case error

    public static func < (lhs: LogLevel, rhs: LogLevel) -> Bool {
        lhs.rawValue < rhs.rawValue
    }

    /// Python's level names as the agent's log lines carry them.
    init?(word: Substring) {
        switch word {
        case "DEBUG": self = .debug
        case "INFO": self = .info
        case "WARNING": self = .warning
        case "ERROR", "CRITICAL": self = .error
        default: return nil
        }
    }
}

/// The log viewer's level choice: that level and above.
public enum LogFilter: String, CaseIterable, Sendable {
    case all
    case info
    case warning
    case error

    public var title: String {
        switch self {
        case .all: "All"
        case .info: "Info"
        case .warning: "Warning"
        case .error: "Error"
        }
    }

    /// A line with no level anywhere above it, such as a start-up error launchd caught before
    /// logging began, shows under every choice but errors only.
    public func admits(_ level: LogLevel?) -> Bool {
        switch self {
        case .all: true
        case .info: level.map { $0 >= .info } ?? true
        case .warning: level.map { $0 >= .warning } ?? true
        case .error: level == .error
        }
    }
}

public struct LogLine: Equatable, Identifiable, Sendable {
    /// The line's place in the reading it came from.
    public let id: Int
    public let text: String
    /// From the line's level word; a line without one, such as a traceback's, belongs to the
    /// line above.
    public let level: LogLevel?

    public init(id: Int, text: String, level: LogLevel?) {
        self.id = id
        self.text = text
        self.level = level
    }
}

public enum LogReader {
    /// The last `maxLines` lines from at most the last `maxBytes` of the file; a line the
    /// byte limit cuts is dropped. A file that cannot be read has no lines, and so has a
    /// symbolic link or anything but a regular file: a log never shows what a link points at.
    public static func tail(_ url: URL, maxBytes: Int = 512 << 10, maxLines: Int = 2000) -> [LogLine] {
        let fd = open(url.path, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
        guard fd >= 0 else { return [] }
        let handle = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        defer { try? handle.close() }
        var info = stat()
        guard fstat(fd, &info) == 0, info.st_mode & S_IFMT == S_IFREG else { return [] }
        guard let size = try? handle.seekToEnd() else { return [] }
        let start = size > UInt64(maxBytes) ? size - UInt64(maxBytes) : 0
        guard (try? handle.seek(toOffset: start)) != nil,
              let data = try? handle.readToEnd()
        else { return [] }
        var texts = String(decoding: data, as: UTF8.self)
            .split(separator: "\n", omittingEmptySubsequences: false)
        if texts.last?.isEmpty == true {
            texts.removeLast()
        }
        if start > 0, !texts.isEmpty {
            texts.removeFirst()
        }
        var level: LogLevel?
        let lines = texts.enumerated().map { index, text in
            level = Self.level(of: text) ?? level
            return LogLine(id: index, text: redact(String(text)), level: level)
        }
        return Array(lines.suffix(maxLines))
    }

    /// A `Bearer` token or a `token=` value becomes `(redacted)`, so neither shows or reaches the
    /// clipboard. The agent logs none today; this is the second line of defence.
    public static func redact(_ line: String) -> String {
        line
            .replacingOccurrences(
                of: #"(?i)(bearer\s+)[A-Za-z0-9._~+/=-]+"#, with: "$1(redacted)", options: .regularExpression
            )
            .replacingOccurrences(
                of: #"(?i)(token=)[^\s&"']+"#, with: "$1(redacted)", options: .regularExpression
            )
    }

    /// A regular file at this path itself, not a link to one.
    public static func isLog(_ url: URL) -> Bool {
        var info = stat()
        return lstat(url.path, &info) == 0 && info.st_mode & S_IFMT == S_IFREG
    }

    /// The level word among the first words: `2026-11-22 05:01:12,345 INFO name message`.
    static func level(of line: Substring) -> LogLevel? {
        line.split(separator: " ", maxSplits: 4, omittingEmptySubsequences: true)
            .prefix(4)
            .lazy
            .compactMap(LogLevel.init(word:))
            .first
    }
}
