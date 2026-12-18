import Foundation
import Testing
import WMKit

struct WmLocatorTests {
    private let home = URL(fileURLWithPath: "/Users/someone", isDirectory: true)

    @Test func localBinMooringWins() {
        let found = WmLocator.locate(home: home) { _ in true }

        #expect(found?.path == "/Users/someone/.local/bin/mooring")
    }

    @Test func thenEachLaunchdPathDirectoryInOrder() {
        var probed: [String] = []
        let found = WmLocator.locate(home: home) { url in
            probed.append(url.path)
            return url.path == "/usr/bin/mooring"
        }

        #expect(found?.path == "/usr/bin/mooring")
        #expect(probed == [
            "/Users/someone/.local/bin/mooring", "/opt/homebrew/bin/mooring", "/usr/local/bin/mooring",
            "/usr/bin/mooring",
        ])
        #expect(WmLocator.locate(home: home) { $0.path == "/sbin/mooring" }?.path == "/sbin/mooring")
    }

    @Test func mooringWinsOverWmInTheSameDirectory() {
        let found = WmLocator.locate(home: home) {
            $0.path == "/Users/someone/.local/bin/wm" || $0.path == "/Users/someone/.local/bin/mooring"
        }

        #expect(found?.path == "/Users/someone/.local/bin/mooring")
    }

    @Test func mooringInALaterDirectoryStillWinsOverWm() {
        let found = WmLocator.locate(home: home) {
            $0.path == "/Users/someone/.local/bin/wm" || $0.path == "/sbin/mooring"
        }

        #expect(found?.path == "/sbin/mooring")
    }

    @Test func wmIsFoundWhenMooringIsMissing() {
        var probed: [String] = []
        let found = WmLocator.locate(home: home) { url in
            probed.append(url.path)
            return url.path == "/opt/homebrew/bin/wm"
        }

        #expect(found?.path == "/opt/homebrew/bin/wm")
        #expect(probed.prefix(8) == [
            "/Users/someone/.local/bin/mooring", "/opt/homebrew/bin/mooring", "/usr/local/bin/mooring",
            "/usr/bin/mooring", "/bin/mooring", "/usr/sbin/mooring", "/sbin/mooring",
            "/Users/someone/.local/bin/wm",
        ])
    }

    @Test func nothingFoundIsNil() {
        #expect(WmLocator.locate(home: home) { _ in false } == nil)
    }

    @Test func theCliSearchIsTheToolSearchForItsNames() {
        let present: Set = ["/usr/local/bin/wm", "/bin/mooring"]
        let isExecutable = { (url: URL) in present.contains(url.path) }

        #expect(
            WmLocator.locate(home: home, isExecutable: isExecutable)
                == ToolLocator.locate(names: WmLocator.names, home: home, isExecutable: isExecutable)
        )
        #expect(WmLocator.locate(home: home, isExecutable: isExecutable)?.path == "/bin/mooring")
    }

    @Test func cliNameIsWmForAWmFileAndMooringOtherwise() {
        #expect(WmLocator.cliName(for: URL(fileURLWithPath: "/Users/someone/.local/bin/wm")) == "wm")
        #expect(WmLocator.cliName(for: URL(fileURLWithPath: "/Users/someone/.local/bin/mooring")) == "mooring")
        #expect(WmLocator.cliName(for: URL(fileURLWithPath: "/tmp/fixture/fake-wm")) == "mooring")
        #expect(WmLocator.cliName(for: nil) == "mooring")
        #expect(WmLocator.names == ["mooring", "wm"])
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
