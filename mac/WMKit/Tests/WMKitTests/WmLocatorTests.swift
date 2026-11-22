import Foundation
import Testing
import WMKit

struct WmLocatorTests {
    private let home = URL(fileURLWithPath: "/Users/someone", isDirectory: true)

    @Test func localBinWmWins() {
        let found = WmLocator.locate(home: home) { _ in true }

        #expect(found?.path == "/Users/someone/.local/bin/wm")
    }

    @Test func thenEachLaunchdPathDirectoryInOrder() {
        var probed: [String] = []
        let found = WmLocator.locate(home: home) { url in
            probed.append(url.path)
            return url.path == "/usr/bin/wm"
        }

        #expect(found?.path == "/usr/bin/wm")
        #expect(probed == [
            "/Users/someone/.local/bin/wm", "/opt/homebrew/bin/wm", "/usr/local/bin/wm", "/usr/bin/wm",
        ])
        #expect(WmLocator.locate(home: home) { $0.path == "/sbin/wm" }?.path == "/sbin/wm")
    }

    @Test func nothingFoundIsNil() {
        #expect(WmLocator.locate(home: home) { _ in false } == nil)
    }

    @Test func theLaunchdPathListMatchesTheAgents() throws {
        let source = try String(
            contentsOf: ContractFiles.repoFolder.appending(path: "agent/wm_agent/install.py"), encoding: .utf8
        )
        let start = try #require(source.range(of: "def launchd_path_env"))
        let end = try #require(source.range(of: "\n\n", range: start.upperBound..<source.endIndex))
        let body = source[start.upperBound..<end.lowerBound]
        let entries = body.matches(of: /"([^"]*)"/).map { String($0.output.1) }
            .filter { $0 != ":" }
            .map { $0.replacingOccurrences(of: "{home}", with: "/Users/someone") }

        #expect(entries.count == 7)
        #expect(WmLocator.launchdPath(home: home) == entries.joined(separator: ":"))
    }
}
