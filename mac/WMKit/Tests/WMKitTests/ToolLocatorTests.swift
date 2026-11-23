import Foundation
import Testing
import WMKit

struct ToolLocatorTests {
    private let home = URL(fileURLWithPath: "/Users/someone", isDirectory: true)

    @Test func theFirstNameInTheFirstDirectoryWins() {
        var probed: [String] = []
        let found = ToolLocator.locate(names: ["gh"], home: home) { url in
            probed.append(url.path)
            return url.path == "/opt/homebrew/bin/gh" || url.path == "/usr/local/bin/gh"
        }

        #expect(found?.path == "/opt/homebrew/bin/gh")
        #expect(probed == ["/Users/someone/.local/bin/gh", "/opt/homebrew/bin/gh"])
    }

    @Test func namesBeforeDirectories() {
        var probed: [String] = []
        let found = ToolLocator.locate(names: ["first", "second"], home: home) { url in
            probed.append(url.path)
            return url.path == "/Users/someone/.local/bin/second" || url.path == "/sbin/first"
        }

        #expect(found?.path == "/sbin/first")
        #expect(probed == [
            "/Users/someone/.local/bin/first", "/opt/homebrew/bin/first", "/usr/local/bin/first",
            "/usr/bin/first", "/bin/first", "/usr/sbin/first", "/sbin/first",
        ])
    }

    @Test func nothingFoundIsNil() {
        #expect(ToolLocator.locate(names: ["gh"], home: home) { _ in false } == nil)
        #expect(ToolLocator.locate(names: [], home: home) { _ in true } == nil)
    }

    @Test func theSearchIsTheLaunchdPathList() {
        #expect(
            ToolLocator.directories(home: home).joined(separator: ":") == WmLocator.launchdPath(home: home)
        )
    }
}
