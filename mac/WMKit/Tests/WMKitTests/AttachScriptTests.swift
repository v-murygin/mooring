import Foundation
import Testing
import WMKit

struct AttachScriptTests {
    private static func folder() throws -> URL {
        let url = FileManager.default.temporaryDirectory
            .appending(path: "wm-test-attach-\(UUID().uuidString)", directoryHint: .isDirectory)
        try FileManager.default.createDirectory(at: url, withIntermediateDirectories: true)
        return url
    }

    @Test func theScriptExecsTmuxOnTheAgentsSocket() {
        let text = AttachScript.text(tmux: "/opt/homebrew/bin/tmux", sessionID: 42)

        #expect(text == "#!/bin/zsh\nexec '/opt/homebrew/bin/tmux' -L wm attach -t cs-42\n")
    }

    @Test func theTmuxPathIsQuotedForTheShell() {
        let text = AttachScript.text(tmux: "/Users/o'neil/my bin/tmux", sessionID: 7)

        #expect(text == "#!/bin/zsh\nexec '/Users/o'\\''neil/my bin/tmux' -L wm attach -t cs-7\n")
    }

    @Test func anIdIsANonNegativeIntegerOnly() throws {
        let folder = try Self.folder()
        defer { try? FileManager.default.removeItem(at: folder) }

        #expect(throws: AttachScript.Refusal.self) {
            try AttachScript.write(in: folder, tmux: "/usr/bin/tmux", sessionID: -1)
        }
        #expect(try FileManager.default.contentsOfDirectory(atPath: folder.path).isEmpty)
    }

    @Test func theFileIsACommandFileWithMode0700() throws {
        let folder = try Self.folder()
        defer { try? FileManager.default.removeItem(at: folder) }

        let url = try AttachScript.write(in: folder, tmux: "/usr/bin/tmux", sessionID: 42)

        #expect(url.lastPathComponent == "wm-attach-cs-42.command")
        let mode = try FileManager.default.attributesOfItem(atPath: url.path)[.posixPermissions] as? Int
        #expect(mode == 0o700)
        #expect(try String(contentsOf: url, encoding: .utf8)
            == AttachScript.text(tmux: "/usr/bin/tmux", sessionID: 42))
    }

    @Test func writingAgainReplacesTheFile() throws {
        let folder = try Self.folder()
        defer { try? FileManager.default.removeItem(at: folder) }

        _ = try AttachScript.write(in: folder, tmux: "/old/tmux", sessionID: 42)
        let url = try AttachScript.write(in: folder, tmux: "/new/tmux", sessionID: 42)

        #expect(try String(contentsOf: url, encoding: .utf8).contains("'/new/tmux'"))
    }

    @Test func filesOlderThanADayAreSwept() throws {
        let folder = try Self.folder()
        defer { try? FileManager.default.removeItem(at: folder) }
        let now = Date()
        let old = try AttachScript.write(in: folder, tmux: "/usr/bin/tmux", sessionID: 1)
        let fresh = try AttachScript.write(in: folder, tmux: "/usr/bin/tmux", sessionID: 2)
        let other = folder.appending(path: "notes.command")
        try Data("keep".utf8).write(to: other)
        for url in [old, other] {
            try FileManager.default.setAttributes(
                [.modificationDate: now.addingTimeInterval(-86_401)], ofItemAtPath: url.path
            )
        }

        AttachScript.sweep(in: folder, now: now)

        let left = try FileManager.default.contentsOfDirectory(atPath: folder.path).sorted()
        #expect(left == [fresh.lastPathComponent, "notes.command"].sorted())
    }
}
