import Foundation
import Testing
@testable import WMKit

struct ToolTerminalFileTests {
    private let folder = TempFolder()
    private let cli = URL(fileURLWithPath: "/Users/owner/.local/bin/mooring")

    @Test func theFileTextExecsTheCliPathWithToolsRun() {
        let text = ToolTerminalFile.text(cli: cli, tool: "claude", action: "update")

        #expect(text == "#!/bin/zsh\nexec '/Users/owner/.local/bin/mooring' tools run claude update\n")
    }

    @Test func aQuoteInThePathIsEscapedForZsh() {
        let odd = URL(fileURLWithPath: "/Users/o'neil/bin/mooring")

        #expect(ToolTerminalFile.text(cli: odd, tool: "uv", action: "update").contains("'/Users/o'\\''neil/bin/mooring'"))
    }

    @Test func theFileIsNamedAfterTheToolAndActionAndHasMode0700() throws {
        let url = try #require(try ToolTerminalFile.write(in: folder.url, cli: cli, tool: "tmux", action: "install"))

        #expect(url.lastPathComponent == "wm-tool-tmux-install.command")
        let mode = try FileManager.default.attributesOfItem(atPath: url.path)[.posixPermissions] as? Int
        #expect(mode == 0o700)
        #expect(try String(contentsOf: url, encoding: .utf8).hasSuffix("tools run tmux install\n"))
    }

    @Test func anEarlierFileIsReplaced() throws {
        _ = try ToolTerminalFile.write(in: folder.url, cli: cli, tool: "uv", action: "update")
        let other = URL(fileURLWithPath: "/opt/bin/mooring")

        let url = try #require(try ToolTerminalFile.write(in: folder.url, cli: other, tool: "uv", action: "update"))

        #expect(try String(contentsOf: url, encoding: .utf8).contains("'/opt/bin/mooring'"))
    }

    @Test(arguments: [
        ("Claude", "update"), ("claude", "Update"), ("", "update"), ("claude", ""),
        ("cl aude", "update"), ("claude", "up;date"), ("../x", "update"), ("claude\n", "update"),
        ("tool1", "update"),
    ])
    func anIdOutsideLowercaseLettersWritesNoFile(tool: String, action: String) throws {
        let url = try ToolTerminalFile.write(in: folder.url, cli: cli, tool: tool, action: action)

        #expect(url == nil)
        #expect(try FileManager.default.contentsOfDirectory(atPath: folder.url.path).isEmpty)
    }

    @Test func theSweepRemovesOnlyItsOwnFilesOlderThanADay() throws {
        let old = try #require(try ToolTerminalFile.write(in: folder.url, cli: cli, tool: "uv", action: "update"))
        let fresh = try #require(try ToolTerminalFile.write(in: folder.url, cli: cli, tool: "tmux", action: "update"))
        let other = folder.file("wm-attach-cs-1.command")
        try Data().write(to: other)
        let now = Date()
        try FileManager.default.setAttributes([.modificationDate: now.addingTimeInterval(-90_000)], ofItemAtPath: old.path)
        try FileManager.default.setAttributes([.modificationDate: now.addingTimeInterval(-90_000)], ofItemAtPath: other.path)

        ToolTerminalFile.sweep(in: folder.url, now: now)

        #expect(!FileManager.default.fileExists(atPath: old.path))
        #expect(FileManager.default.fileExists(atPath: fresh.path))
        #expect(FileManager.default.fileExists(atPath: other.path))
    }
}
