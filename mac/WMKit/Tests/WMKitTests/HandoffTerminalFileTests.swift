import Foundation
import Testing
@testable import WMKit

struct HandoffTerminalFileTests {
    private let folder = TempFolder()
    private let cli = URL(fileURLWithPath: "/Users/owner/.local/bin/mooring")

    @Test func fileNameHoldsTheSessionNumber() {
        #expect(HandoffTerminalFile.fileName(sessionID: 40) == "wm-continue-40.command")
    }

    @Test func textHoldsOnlyTheIdAndCli() {
        #expect(HandoffTerminalFile.text(cli: cli, sessionID: 40)
            == "#!/bin/zsh\nexec '/Users/owner/.local/bin/mooring' continue 40\n")
    }

    @Test func quotesTheCliPath() {
        let odd = URL(fileURLWithPath: "/Users/o'neil/bin/mooring")

        #expect(HandoffTerminalFile.text(cli: odd, sessionID: 7).contains("exec '/Users/o'\\''neil/bin/mooring' continue 7"))
    }

    @Test(arguments: [0, -1, -40, Int.min])
    func refusesAnIDThatIsNotAPositiveNumber(id: Int) throws {
        #expect(try HandoffTerminalFile.write(in: folder.url, cli: cli, sessionID: id) == nil)
        #expect(try FileManager.default.contentsOfDirectory(atPath: folder.url.path).isEmpty)
    }

    @Test func fileIs0700() throws {
        let url = try #require(try HandoffTerminalFile.write(in: folder.url, cli: cli, sessionID: 40))

        #expect(url.lastPathComponent == "wm-continue-40.command")
        let mode = try FileManager.default.attributesOfItem(atPath: url.path)[.posixPermissions] as? Int
        #expect(mode == 0o700)
        #expect(try String(contentsOf: url, encoding: .utf8).hasSuffix("' continue 40\n"))
    }

    @Test func anEarlierFileIsReplaced() throws {
        _ = try HandoffTerminalFile.write(in: folder.url, cli: cli, sessionID: 40)
        let other = URL(fileURLWithPath: "/opt/bin/mooring")

        let url = try #require(try HandoffTerminalFile.write(in: folder.url, cli: other, sessionID: 40))

        #expect(try String(contentsOf: url, encoding: .utf8).contains("'/opt/bin/mooring'"))
    }

    @Test func sweepsOldFiles() throws {
        let old = try #require(try HandoffTerminalFile.write(in: folder.url, cli: cli, sessionID: 40))
        let fresh = try #require(try HandoffTerminalFile.write(in: folder.url, cli: cli, sessionID: 41))
        let other = folder.file("wm-tool-uv-update.command")
        try Data().write(to: other)
        let now = Date()
        try FileManager.default.setAttributes([.modificationDate: now.addingTimeInterval(-90_000)], ofItemAtPath: old.path)
        try FileManager.default.setAttributes([.modificationDate: now.addingTimeInterval(-90_000)], ofItemAtPath: other.path)

        HandoffTerminalFile.sweep(in: folder.url, now: now)

        #expect(!FileManager.default.fileExists(atPath: old.path))
        #expect(FileManager.default.fileExists(atPath: fresh.path))
        #expect(FileManager.default.fileExists(atPath: other.path))
    }
}
