import Foundation
import Testing
@testable import WMKit

@MainActor
@Suite(.timeLimit(.minutes(1)))
struct ToolsStoreTests {
    private let home = URL(fileURLWithPath: "/Users/owner", isDirectory: true)
    private let state = TempFolder()

    private func stores(_ fake: FakeWm) -> (ToolsStore, ActionRunner) {
        let client = WmClient(
            wm: fake.url, home: home, user: "owner", sshAuthSock: nil, timeout: { _ in .seconds(8) }
        )
        let status = StatusStore(stateDir: state.url, client: client, isAlive: { _ in true })
        return (ToolsStore(status: status), ActionRunner(status: status))
    }

    private func toolsWm(_ body: String) throws -> FakeWm {
        let fake = try FakeWm("""
            case "$1" in
              tools) \(body) ;;
              *) echo '{}' ;;
            esac
            """)
        try fake.answer(String(decoding: try ContractFiles.data("wm-tools-v1.json"), as: UTF8.self), as: "tools.json")
        return fake
    }

    private func loaded(_ fake: FakeWm) async throws -> (ToolsStore, ActionRunner) {
        let (tools, runner) = stores(fake)
        await tools.load()
        return (tools, runner)
    }

    @Test func whileOneRunsEveryOtherActionIsDisabled() async throws {
        let fake = try toolsWm(
            "if [ \"$2\" = run ]; then echo '{\"t\":\"line\",\"text\":\"working\"}'; sleep 1; else cat \"$DIR/tools.json\"; fi"
        )
        let (tools, runner) = try await loaded(fake)
        let report = try #require(tools.report)
        let uv = try #require(report.tools.first { $0.id == "uv" })
        let update = ToolFixtures.action(uv, "update")
        // The contract's scan names a holder, so the buttons already wait.
        #expect(tools.locked(by: runner))

        let run = Task {
            await runner.run(.toolsRun(tool: "uv", action: "update"), key: .tool(id: "uv", action: "update"), title: "Update uv")
        }
        #expect(await eventually { runner.isBusy })

        #expect(tools.locked(by: runner))
        #expect(tools.step(for: uv, action: update, runner: runner) == .refused("Another install is running"))
        _ = await run.value
    }

    @Test func aFreeScanLetsAnActionRunAfterConfirm() async throws {
        let fake = try toolsWm("cat \"$DIR/tools.json\"")
        try fake.answer(
            String(
                decoding: try JSONSerialization.data(withJSONObject: {
                    var object = try ContractFiles.object("wm-tools-v1.json")
                    object["busy"] = NSNull()
                    return object
                }()),
                as: UTF8.self
            ),
            as: "tools.json"
        )
        let (tools, runner) = try await loaded(fake)
        let uv = try #require(tools.report?.tools.first { $0.id == "uv" })

        #expect(!tools.locked(by: runner))
        let step = tools.step(for: uv, action: ToolFixtures.action(uv, "update"), runner: runner)

        guard case .confirm(let request) = step else {
            Issue.record("expected a confirm, got \(step)")
            return
        }
        #expect(request.command == .toolsRun(tool: "uv", action: "update"))
        #expect(request.title == "Update uv")
        #expect(request.confirm.title == "Update uv?")
        #expect(fake.calls().allSatisfy { !$0.hasPrefix("tools|run|") })
    }

    @Test func copyRowsNeverRun() async throws {
        let fake = try toolsWm("cat \"$DIR/tools.json\"")
        try fake.answer(
            String(
                decoding: try JSONSerialization.data(withJSONObject: {
                    var object = try ContractFiles.object("wm-tools-v1.json")
                    object["busy"] = NSNull()
                    return object
                }()),
                as: UTF8.self
            ),
            as: "tools.json"
        )
        let (tools, runner) = try await loaded(fake)
        let claude = try #require(tools.report?.tools.first { $0.id == "claude" })
        let brew = try #require(tools.report?.tools.first { $0.id == "brew" })

        let signIn = tools.step(for: claude, action: ToolFixtures.action(claude, "signin"), runner: runner)
        let install = tools.step(for: brew, action: ToolFixtures.action(brew, "install"), runner: runner)

        #expect(signIn == .copy("claude"))
        guard case .copy(let line) = install else {
            Issue.record("expected a copy, got \(install)")
            return
        }
        #expect(line.hasPrefix("/bin/bash -c"))
        #expect(!runner.isBusy)
        #expect(fake.calls().allSatisfy { !$0.hasPrefix("tools|run|") })
    }

    @Test func theAccessCheckAnswersWithTheAccountsItRead() async throws {
        let fake = try FakeWm(answering: String(
            decoding: try ContractFiles.data("wm-tools-prepare-v1.json"), as: UTF8.self
        ))
        let (tools, _) = stores(fake)

        await tools.checkCswap()

        #expect(tools.cswapCheck == .reads(accounts: 2, agentReadAt: utc("2026-11-22T05:00:40Z")))
        #expect(!tools.checking)
    }

    @Test func aFailedAccessCheckShowsCswapsOwnMessage() async throws {
        let fake = try FakeWm(
            answering: #"{"v":1,"ok":false,"error":{"code":"cswap_failed","message":"Keychain is locked"}}"#,
            exit: 1
        )
        let (tools, _) = stores(fake)

        await tools.checkCswap()

        #expect(tools.cswapCheck == .failed(code: "cswap_failed", message: "Keychain is locked"))
    }

    @Test func theAccessCheckLocksEveryOtherAction() async throws {
        let fake = try FakeWm("sleep 1; echo '{\"v\":1,\"ok\":true,\"accounts\":1}'")
        let (tools, runner) = stores(fake)

        let check = Task { await tools.checkCswap() }
        #expect(await eventually { tools.checking })

        #expect(tools.lock(by: runner) == .accessCheck)
        #expect(runner.actionsLocked)
        let refused = await runner.run(
            .toolsRun(tool: "uv", action: "update"), key: .tool(id: "uv", action: "update"), title: "Update uv"
        )
        #expect(refused.message == "The cswap access check is running")
        await check.value
        #expect(!tools.locked(by: runner))
        #expect(!runner.actionsLocked)
    }
}
