import Foundation
import Testing
@testable import WMKit

@MainActor
@Suite(.timeLimit(.minutes(1)))
struct BootstrapUpdateTests {
    private let home = URL(fileURLWithPath: "/Users/owner", isDirectory: true)
    private let state = TempFolder()
    private let tools = TempFolder()

    /// A store whose shell command is a fake that prints `uvToolDir` the way `uv tool dir` does.
    private func store(_ shell: FakeWm) -> StatusStore {
        let client = WmClient(
            wm: shell.url, home: home, user: "owner", sshAuthSock: nil, shell: shell.url
        )
        return StatusStore(stateDir: state.url, client: client, isAlive: { _ in true })
    }

    private func writeReceipt(_ text: String) throws {
        let folder = tools.url.appending(path: "workflow-murygin", directoryHint: .isDirectory)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        try text.write(to: folder.appending(path: "uv-receipt.toml"), atomically: true, encoding: .utf8)
    }

    @Test func commandFromReceipt() async throws {
        let receipt = ContractFiles.repoFolder.appending(path: "agent/tests/fixtures/uv-receipt.toml")
        try writeReceipt(String(contentsOf: receipt, encoding: .utf8))
        let shell = try FakeWm("echo 'warning: a newer uv is out'\necho '\(tools.url.path)'")

        let prepared = await BootstrapUpdate.prepare(status: store(shell), version: SemVer(0, 5, 0))

        #expect(
            prepared == .success(BootstrapPlan(
                command: "uv tool install --force 'git+file:///scratch/repo@v0.5.0#subdirectory=pkg' && wm install --watchdog",
                downloads: "file:///scratch/repo"
            ))
        )
        #expect(shell.calls() == ["-c|uv tool dir|"])
    }

    @Test func theTagIsVPlusTheAppVersion() {
        let source = "git+ssh://git@github.com/owner/repo@{tag}#subdirectory=agent"
        #expect(
            BootstrapUpdate.command(source: source, version: SemVer(0, 6, 1))
                == "uv tool install --force 'git+ssh://git@github.com/owner/repo@v0.6.1#subdirectory=agent'"
                + " && wm install --watchdog"
        )
    }

    @Test func aQuoteInTheSourceStaysInsideTheArgument() {
        #expect(
            BootstrapUpdate.command(source: "git+file:///it's@{tag}", version: SemVer(0, 5, 0))
                == #"uv tool install --force 'git+file:///it'\''s@v0.5.0' && wm install --watchdog"#
        )
    }

    @Test func noReceiptSaysWhyAndRunsNothingElse() async throws {
        let shell = try FakeWm("echo '\(tools.url.path)'")

        let prepared = await BootstrapUpdate.prepare(status: store(shell), version: SemVer(0, 5, 0))

        let receipt = tools.url.appending(path: "workflow-murygin/uv-receipt.toml").path
        #expect(prepared == .failure(BootstrapProblem("Cannot find the install source: no git requirement in \(receipt)")))
        #expect(shell.calls().count == 1)
    }

    @Test func aHangingUvToolDirEndsAtItsWallWithAClearMessage() async throws {
        let shell = try FakeWm("sleep 5")
        let client = WmClient(
            wm: shell.url, home: home, user: "owner", sshAuthSock: nil,
            timeout: { $0 == .toolDir ? .seconds(1) : $0.timeout }, shell: shell.url
        )
        let status = StatusStore(stateDir: state.url, client: client, isAlive: { _ in true })

        let prepared = await BootstrapUpdate.prepare(status: status, version: SemVer(0, 5, 0))

        #expect(prepared == .failure(BootstrapProblem(
            "Cannot find the install source: uv tool dir did not answer in 1 s"
        )))
        #expect(WmCommand.toolDir.timeout == .seconds(30))
    }

    @Test func aFailingUvToolDirSaysWhy() async throws {
        let shell = try FakeWm("echo 'uv: command not found'\nexit 127")

        let prepared = await BootstrapUpdate.prepare(status: store(shell), version: SemVer(0, 5, 0))

        #expect(
            prepared == .failure(BootstrapProblem(
                "Cannot find the install source: uv tool dir failed (exit 127): uv: command not found"
            ))
        )
    }
}
