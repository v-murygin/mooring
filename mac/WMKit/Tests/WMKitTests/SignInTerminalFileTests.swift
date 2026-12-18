import Foundation
import Testing
@testable import WMKit

struct SignInTerminalFileTests {
    private let folder = TempFolder()
    private let cli = URL(fileURLWithPath: "/Users/owner/.local/bin/mooring")
    private let known = ["claude", "codex", "hermes", "agy", "opencode"]

    @Test func textHoldsOnlyIdsAndCli() throws {
        #expect(SignInTerminalFile.fileName(agent: "codex", id: 2) == "wm-signin-codex-2.command")
        #expect(SignInTerminalFile.text(cli: cli, agent: "codex", id: 2)
            == "#!/bin/zsh\nexec '/Users/owner/.local/bin/mooring' accounts signin codex 2\n")
        let url = try #require(try SignInTerminalFile.write(in: folder.url, cli: cli, agent: "codex", id: 2, knownAgents: known))
        #expect(url.lastPathComponent == "wm-signin-codex-2.command")
        #expect(try String(contentsOf: url, encoding: .utf8)
            == "#!/bin/zsh\nexec '/Users/owner/.local/bin/mooring' accounts signin codex 2\n")
    }

    @Test func quotesTheCliPath() {
        let odd = URL(fileURLWithPath: "/Users/o'neil/bin/mooring")

        #expect(SignInTerminalFile.text(cli: odd, agent: "agy", id: 1)
            .contains("exec '/Users/o'\\''neil/bin/mooring' accounts signin agy 1"))
    }

    @Test(arguments: [
        "gemini", "Codex", "", "co dex", "codex;rm", "../codex", "codex\n", "1codex", "-codex",
        String(repeating: "a", count: 33),
    ])
    func refusesUnknownAgent(agent: String) throws {
        let knownToo = known + [agent]
        let listed = agent == "gemini" ? known : knownToo

        let url = try SignInTerminalFile.write(in: folder.url, cli: cli, agent: agent, id: 1, knownAgents: listed)

        #expect(url == nil)
        #expect(try FileManager.default.contentsOfDirectory(atPath: folder.url.path).isEmpty)
    }

    @Test func aKnownAgentOfTheLongestShapeWrites() throws {
        let long = "a" + String(repeating: "-9", count: 15) + "z"

        #expect(try SignInTerminalFile.write(in: folder.url, cli: cli, agent: long, id: 1, knownAgents: [long]) != nil)
    }

    @Test(arguments: [0, -1, Int.min])
    func refusesNonPositiveID(id: Int) throws {
        let url = try SignInTerminalFile.write(in: folder.url, cli: cli, agent: "codex", id: id, knownAgents: known)

        #expect(url == nil)
        #expect(try FileManager.default.contentsOfDirectory(atPath: folder.url.path).isEmpty)
    }

    @Test func fileIs0700() throws {
        let url = try #require(try SignInTerminalFile.write(in: folder.url, cli: cli, agent: "agy", id: 1, knownAgents: known))

        let mode = try FileManager.default.attributesOfItem(atPath: url.path)[.posixPermissions] as? Int
        #expect(mode == 0o700)
    }

    @Test func anEarlierFileIsReplaced() throws {
        _ = try SignInTerminalFile.write(in: folder.url, cli: cli, agent: "codex", id: 1, knownAgents: known)
        let other = URL(fileURLWithPath: "/opt/bin/mooring")

        let url = try #require(try SignInTerminalFile.write(in: folder.url, cli: other, agent: "codex", id: 1, knownAgents: known))

        #expect(try String(contentsOf: url, encoding: .utf8).contains("'/opt/bin/mooring'"))
    }

    @Test func sweepsOldFiles() throws {
        let old = try #require(try SignInTerminalFile.write(in: folder.url, cli: cli, agent: "codex", id: 1, knownAgents: known))
        let fresh = try #require(try SignInTerminalFile.write(in: folder.url, cli: cli, agent: "codex", id: 2, knownAgents: known))
        let other = folder.file("wm-tool-uv-update.command")
        try Data().write(to: other)
        let now = Date()
        for url in [old, other] {
            try FileManager.default.setAttributes([.modificationDate: now.addingTimeInterval(-90_000)], ofItemAtPath: url.path)
        }

        SignInTerminalFile.sweep(in: folder.url, now: now)

        #expect(!FileManager.default.fileExists(atPath: old.path))
        #expect(FileManager.default.fileExists(atPath: fresh.path))
        #expect(FileManager.default.fileExists(atPath: other.path))
    }

    @MainActor
    @Test func openSweepsWritesAndHandsTheFileToTerminal() throws {
        let terminal = RecordingTerminal()
        let old = folder.file("wm-signin-codex-9.command")
        try Data().write(to: old)
        try FileManager.default.setAttributes([.modificationDate: Date().addingTimeInterval(-90_000)], ofItemAtPath: old.path)

        let failure = SignInTerminalFile.open(
            agent: "codex", id: 2, cli: cli, knownAgents: known, in: folder.url, with: terminal
        )

        #expect(failure == nil)
        #expect(terminal.opened == [folder.url.appending(path: "wm-signin-codex-2.command")])
        #expect(!FileManager.default.fileExists(atPath: old.path))
    }

    @MainActor
    @Test func openRefusesAnUnknownAgentAndOpensNothing() {
        let terminal = RecordingTerminal()

        let failure = SignInTerminalFile.open(
            agent: "gemini", id: 1, cli: cli, knownAgents: known, in: folder.url, with: terminal
        )

        #expect(failure == "Sign In failed: the command could not be written")
        #expect(terminal.opened.isEmpty)
    }
}
