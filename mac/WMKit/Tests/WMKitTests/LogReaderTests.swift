import Foundation
import Testing
import WMKit

struct LogReaderTests {
    static func file(_ text: String) throws -> (TempFolder, URL) {
        let folder = TempFolder()
        let url = folder.file("agent.log")
        try text.write(to: url, atomically: true, encoding: .utf8)
        return (folder, url)
    }

    static func line(_ number: Int, _ level: String = "INFO") -> String {
        "2026-11-22 05:01:12,345 \(level) wm_agent.daemon line \(number)"
    }

    @Test func theLast2000Lines() throws {
        let text = (1...3000).map { Self.line($0) }.joined(separator: "\n") + "\n"
        let (folder, url) = try Self.file(text)
        let lines = LogReader.tail(url)
        #expect(lines.count == 2000)
        #expect(lines.first?.text == Self.line(1001))
        #expect(lines.last?.text == Self.line(3000))
        _ = folder
    }

    @Test func atMost512KBFromTheEnd() throws {
        let padding = String(repeating: "x", count: 1000)
        let text = (1...1000).map { Self.line($0) + " " + padding }.joined(separator: "\n") + "\n"
        let (folder, url) = try Self.file(text)
        let lines = LogReader.tail(url)
        let bytes = lines.reduce(0) { $0 + $1.text.utf8.count + 1 }
        #expect(bytes <= 512 << 10)
        #expect(lines.count > 400)
        #expect(lines.last?.text == Self.line(1000) + " " + padding)
        _ = folder
    }

    @Test func aCutFirstLineIsDropped() throws {
        let text = (1...10).map { Self.line($0) }.joined(separator: "\n") + "\n"
        let (folder, url) = try Self.file(text)
        let lineBytes = Self.line(10).utf8.count + 1
        let lines = LogReader.tail(url, maxBytes: lineBytes * 3 + 5)
        #expect(lines.map(\.text) == [Self.line(8), Self.line(9), Self.line(10)])
        _ = folder
    }

    @Test func aWholeFileKeepsItsFirstLine() throws {
        let (folder, url) = try Self.file(Self.line(1) + "\n" + Self.line(2))
        #expect(LogReader.tail(url).map(\.text) == [Self.line(1), Self.line(2)])
        _ = folder
    }

    @Test(arguments: [
        ("DEBUG", LogLevel.debug),
        ("INFO", .info),
        ("WARNING", .warning),
        ("ERROR", .error),
        ("CRITICAL", .error),
    ])
    func aLevelWordSetsTheLevel(word: String, level: LogLevel) throws {
        let (folder, url) = try Self.file(Self.line(1, word) + "\n")
        #expect(LogReader.tail(url).map(\.level) == [level])
        _ = folder
    }

    @Test func aLevelWordInTheMessageIsNotTheLevel() throws {
        let (folder, url) = try Self.file("2026-11-22 05:01:12,345 INFO wm_agent.x the word ERROR here\n")
        #expect(LogReader.tail(url).map(\.level) == [.info])
        _ = folder
    }

    @Test func linesWithoutALevelWordBelongToTheLineAbove() throws {
        let text = """
            2026-11-22 05:01:12,345 ERROR wm_agent.daemon pass failed
            Traceback (most recent call last):
              File "daemon.py", line 3, in run
            TimeoutError
            2026-11-22 05:01:13,000 INFO wm_agent.daemon next pass

            """
        let (folder, url) = try Self.file(text)
        #expect(LogReader.tail(url).map(\.level) == [.error, .error, .error, .error, .info])
        _ = folder
    }

    @Test func aFirstLineWithoutALevelHasNone() throws {
        let (folder, url) = try Self.file("starting up\n" + Self.line(1, "WARNING") + "\n")
        #expect(LogReader.tail(url).map(\.level) == [nil, .warning])
        _ = folder
    }

    @Test func aMissingFileReadsAsNoLines() {
        let folder = TempFolder()
        #expect(LogReader.tail(folder.file("none.log")).isEmpty)
    }

    @Test func theFilterKeepsALevelAndAbove() {
        let levels: [LogLevel?] = [nil, .debug, .info, .warning, .error]
        #expect(levels.filter { LogFilter.all.admits($0) }.count == 5)
        #expect(levels.filter { LogFilter.info.admits($0) } == [nil, .info, .warning, .error])
        #expect(levels.filter { LogFilter.warning.admits($0) } == [nil, .warning, .error])
        #expect(levels.filter { LogFilter.error.admits($0) } == [.error])
    }

    @Test func aSymbolicLinkReadsAsNoLines() throws {
        let folder = TempFolder()
        let target = folder.file("secret.txt")
        try "2026-11-22 05:01:12,345 INFO x the target's text\n".write(to: target, atomically: true, encoding: .utf8)
        let link = folder.file("agent.log")
        try FileManager.default.createSymbolicLink(at: link, withDestinationURL: target)
        #expect(LogReader.tail(link).isEmpty)
        #expect(!LogReader.isLog(link))
        #expect(LogReader.isLog(target))
    }

    @Test func aLinkIsNotCopiedIntoTheDiagnostics() async throws {
        let folder = TempFolder()
        let target = folder.file("secret.txt")
        try "token line\n".write(to: target, atomically: true, encoding: .utf8)
        let link = folder.file("agent.log")
        try FileManager.default.createSymbolicLink(at: link, withDestinationURL: target)
        #expect(await LogStore.lastLines(link, count: 200).isEmpty)
        #expect(await LogStore.lastLines(target, count: 200) == ["token line"])
    }

    @Test func aPipeReadsAsNoLinesWithoutWaiting() throws {
        let folder = TempFolder()
        let pipe = folder.file("agent.log")
        #expect(mkfifo(pipe.path, 0o600) == 0)
        #expect(LogReader.tail(pipe).isEmpty)
        #expect(!LogReader.isLog(pipe))
    }

    @Test func aBearerTokenOrATokenValueIsRedacted() throws {
        let text = """
            2026-11-22 05:01:12,345 INFO wm_agent.http Authorization: Bearer abc.DEF-123_x
            2026-11-22 05:01:12,345 INFO wm_agent.http GET /join?token=s3cr3t&name=mac done
            2026-11-22 05:01:12,345 INFO wm_agent.http a token word stays

            """
        let (folder, url) = try Self.file(text)
        #expect(LogReader.tail(url).map(\.text) == [
            "2026-11-22 05:01:12,345 INFO wm_agent.http Authorization: Bearer (redacted)",
            "2026-11-22 05:01:12,345 INFO wm_agent.http GET /join?token=(redacted)&name=mac done",
            "2026-11-22 05:01:12,345 INFO wm_agent.http a token word stays",
        ])
        _ = folder
    }
}
