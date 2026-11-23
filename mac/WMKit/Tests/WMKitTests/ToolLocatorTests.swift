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

    @Test func anExecutableFolderIsNotATool() throws {
        let home = TempFolder()
        let bin = home.url.appending(path: ".local/bin", directoryHint: .isDirectory)
        let name = "wm-test-tool-\(UUID().uuidString)"
        let folder = bin.appending(path: name, directoryHint: .isDirectory)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: folder.path)

        #expect(!ToolLocator.isExecutableFile(folder))
        #expect(ToolLocator.locate(names: [name], home: home.url) == nil)
    }

    @Test func anExecutableFileIsATool() throws {
        let home = TempFolder()
        let bin = home.url.appending(path: ".local/bin", directoryHint: .isDirectory)
        try FileManager.default.createDirectory(at: bin, withIntermediateDirectories: true)
        let name = "wm-test-tool-\(UUID().uuidString)"
        let tool = bin.appending(path: name)
        try "#!/bin/sh\n".write(to: tool, atomically: true, encoding: .utf8)
        let plain = bin.appending(path: name + "-plain")
        try "text".write(to: plain, atomically: true, encoding: .utf8)
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: tool.path)
        try FileManager.default.setAttributes([.posixPermissions: 0o644], ofItemAtPath: plain.path)

        #expect(ToolLocator.isExecutableFile(tool))
        #expect(!ToolLocator.isExecutableFile(plain))
        #expect(ToolLocator.locate(names: [name], home: home.url)?.path == tool.path)
    }

    @Test func theSearchIsTheLaunchdPathList() {
        #expect(
            ToolLocator.directories(home: home).joined(separator: ":") == WmLocator.launchdPath(home: home)
        )
    }
}
