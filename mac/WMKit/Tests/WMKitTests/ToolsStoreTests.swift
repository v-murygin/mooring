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

    // MARK: Update checks

    private let clock = utc("2026-11-22T12:00:00Z")

    private func toolsAnswer(checkedAt: String?, busy: Bool = false, _ edit: (inout [String: Any]) -> Void = { _ in }) throws -> String {
        var object = try ContractFiles.object("wm-tools-v1.json")
        object["latest_checked_at"] = checkedAt ?? NSNull()
        if !busy { object["busy"] = NSNull() }
        edit(&object)
        return String(decoding: try ContractFiles.json(object), as: UTF8.self)
    }

    /// A wm that answers status, tools, tools latest and a tool run.
    private func updatesWm(checkedAt: String?, status: String = "wm-status-v1.json", busy: Bool = false) throws -> FakeWm {
        let fake = try FakeWm("""
            case "$1" in
              status) cat "$DIR/status.json" ;;
              tools)
                case "$2" in
                  latest) cat "$DIR/latest.json" ;;
                  run) echo '{"t":"start","tool":"uv","action":"update","display":"uv self update"}'; sleep 1; echo '{"t":"done","ok":true,"exit":0,"seconds":1.0,"error":null,"tool":null}' ;;
                  *) cat "$DIR/tools.json" ;;
                esac ;;
              *) echo '{}' ;;
            esac
            """)
        try fake.answer(String(decoding: try ContractFiles.data(status), as: UTF8.self), as: "status.json")
        try fake.answer(try toolsAnswer(checkedAt: checkedAt, busy: busy), as: "tools.json")
        try fake.answer(try toolsAnswer(checkedAt: "2026-11-22T11:59:00Z", busy: busy) { object in
            var rows = object["tools"] as! [[String: Any]]
            rows[0]["update"] = "available"
            object["tools"] = rows
        }, as: "latest.json")
        return fake
    }

    private func opened(_ fake: FakeWm) async -> (ToolsStore, ActionRunner, StatusStore) {
        let client = WmClient(
            wm: fake.url, home: home, user: "owner", sshAuthSock: nil, timeout: { _ in .seconds(8) }
        )
        let clock = clock
        let status = StatusStore(stateDir: state.url, client: client, now: { clock }, isAlive: { _ in true })
        await status.refresh()
        return (ToolsStore(status: status), ActionRunner(status: status, now: { clock }), status)
    }

    private func latestCalls(_ fake: FakeWm) -> Int {
        fake.calls().filter { $0 == "tools|latest|--json|" }.count
    }

    @Test func opensWithoutCheckingWhenTheLastCheckIsRecent() async throws {
        let fake = try updatesWm(checkedAt: "2026-11-22T07:00:00Z")
        let (tools, _, _) = await opened(fake)

        await tools.refreshOnOpen()

        #expect(latestCalls(fake) == 0)
        #expect(!tools.checkDue(now: clock))
    }

    @Test func opensAndChecksWhenTheLastCheckIsOlderThanSixHours() async throws {
        let fake = try updatesWm(checkedAt: "2026-11-22T05:59:00Z")
        let (tools, _, _) = await opened(fake)

        await tools.refreshOnOpen()

        #expect(latestCalls(fake) == 1)
        #expect(tools.report?.latestCheckedAt == utc("2026-11-22T11:59:00Z"))
    }

    @Test func opensAndChecksWhenNothingWasEverChecked() async throws {
        let fake = try updatesWm(checkedAt: nil)
        let (tools, _, _) = await opened(fake)

        await tools.refreshOnOpen()

        #expect(latestCalls(fake) == 1)
    }

    @Test func sixHoursExactlyIsNotOlder() async throws {
        let fake = try updatesWm(checkedAt: "2026-11-22T06:00:00Z")
        let (tools, _, _) = await opened(fake)
        await tools.load()

        #expect(!tools.checkDue(now: clock))
        #expect(tools.checkDue(now: clock.addingTimeInterval(1)))
    }

    @Test func checkNowRunsToolsLatestAndShowsItsVerdicts() async throws {
        let fake = try updatesWm(checkedAt: "2026-11-22T11:00:00Z")
        let (tools, _, _) = await opened(fake)
        await tools.load()
        #expect(tools.report?.tools.first?.update == .current)

        await tools.checkLatest()

        #expect(latestCalls(fake) == 1)
        #expect(tools.report?.tools.first?.update == .available)
        #expect(!tools.checkingLatest)
    }

    @Test func aFinishedToolRunRediscoversWithoutFetchingVersions() async throws {
        let fake = try updatesWm(checkedAt: "2026-11-22T11:00:00Z")
        let (tools, runner, status) = await opened(fake)
        let after = ActionRunner(status: status, now: { [clock] in clock }, afterRun: { command, _ in
            await tools.rediscover(after: command)
        })
        _ = runner
        await tools.load()
        let before = fake.calls().filter { $0 == "tools|--json|" }.count

        _ = await after.run(
            .toolsRun(tool: "uv", action: "update"), key: .tool(id: "uv", action: "update"), title: "Update uv"
        )

        #expect(fake.calls().filter { $0 == "tools|--json|" }.count == before + 1)
        #expect(latestCalls(fake) == 0)
    }

    @Test func whileARunHoldsTheLockEveryOtherButtonAndCheckNowAreDisabled() async throws {
        let fake = try updatesWm(checkedAt: "2026-11-22T11:00:00Z")
        let (tools, runner, _) = await opened(fake)
        await tools.load()
        let cswap = try #require(tools.report?.tools.first { $0.id == "cswap" })
        let update = ToolFixtures.action(cswap, "update")
        #expect(tools.checkNowButton(runner: runner).enabled)
        #expect(tools.button(for: cswap, action: update, runner: runner).enabled)

        let run = Task {
            await runner.run(.toolsRun(tool: "uv", action: "update"), key: .tool(id: "uv", action: "update"), title: "Update uv")
        }
        #expect(await eventually { runner.isBusy })

        let checkNow = tools.checkNowButton(runner: runner)
        #expect(!checkNow.enabled)
        #expect(checkNow.help == "Another install is running")
        let button = tools.button(for: cswap, action: update, runner: runner)
        #expect(!button.enabled)
        #expect(button.help == "Another install is running")
        _ = await run.value
        #expect(tools.checkNowButton(runner: runner).enabled)
    }

    @Test func aHolderOutsideThisAppAlsoDisablesCheckNow() async throws {
        let fake = try updatesWm(checkedAt: "2026-11-22T11:00:00Z", busy: true)
        let (tools, runner, _) = await opened(fake)
        await tools.load()

        #expect(!tools.checkNowButton(runner: runner).enabled)
    }

    @Test func anAgentFrom05NeverChecksAndSaysToUpdateIt() async throws {
        let fake = try updatesWm(checkedAt: nil, status: "wm-status-0.5-v1.json")
        let (tools, runner, _) = await opened(fake)

        await tools.refreshOnOpen()

        #expect(latestCalls(fake) == 0)
        #expect(tools.updatesFooter == "Update the agent to see which tools have updates")
        #expect(!tools.checkNowButton(runner: runner).enabled)
    }

    @Test func theFooterSaysWhenItWasCheckedOrThatItWasNot() async throws {
        let checked = try updatesWm(checkedAt: "2026-11-22T11:00:00Z")
        let (withCheck, _, _) = await opened(checked)
        await withCheck.load()
        let never = try updatesWm(checkedAt: nil)
        let (without, _, _) = await opened(never)
        await without.load()

        #expect(withCheck.updatesFooter.hasPrefix("Checked for updates at "))
        #expect(without.updatesFooter == "Not checked for updates yet")
    }

    @Test func tmuxUpdateWaitsWhileSessionsAreLive() async throws {
        let fake = try updatesWm(checkedAt: "2026-11-22T11:00:00Z")
        try fake.answer(try toolsAnswer(checkedAt: "2026-11-22T11:00:00Z") { object in
            var rows = object["tools"] as! [[String: Any]]
            let index = rows.firstIndex { $0["id"] as? String == "tmux" }!
            rows[index]["update"] = "available"
            rows[index]["actions"] = [[
                "id": "update", "label": "Update", "kind": "run", "runnable": true,
                "display": "brew upgrade tmux", "downloads": NSNull(), "vendor": "Homebrew",
                "site": NSNull(), "unavailable": NSNull(),
            ]]
            object["tools"] = rows
        }, as: "tools.json")
        let (tools, runner, status) = await opened(fake)
        try ContractFiles.data("status-v1.json").write(to: state.file("status.json"))
        status.start()
        #expect(await eventually { status.agent?.sessionsLive == 1 })
        await tools.load()
        let tmux = try #require(tools.report?.tools.first { $0.id == "tmux" })

        let button = tools.button(for: tmux, action: ToolFixtures.action(tmux, "update"), runner: runner)

        #expect(!button.enabled)
        #expect(button.help?.hasPrefix("Update tmux when no session runs") == true)
        status.stop()
    }

    @Test func theTerminalFileRunsTheCliThisAppFound() async throws {
        let fake = try updatesWm(checkedAt: nil)
        let (tools, _, _) = await opened(fake)
        let folder = TempFolder()

        let url = try #require(try tools.terminalFile(in: folder.url, tool: "uv", action: "update"))

        #expect(try String(contentsOf: url, encoding: .utf8) == "#!/bin/zsh\nexec '\(fake.url.path)' tools run uv update\n")
        #expect(try tools.terminalFile(in: folder.url, tool: "Bad Id", action: "update") == nil)
    }

    // MARK: After Open in Terminal, a failed check, a stale run line

    private func busyThenFreeWm(busyScans: Int) throws -> FakeWm {
        let fake = try updatesWm(checkedAt: "2026-11-22T11:00:00Z")
        try fake.answer(try toolsAnswer(checkedAt: "2026-11-22T11:00:00Z", busy: true), as: "busy.json")
        try fake.answer(try toolsAnswer(checkedAt: "2026-11-22T11:00:00Z"), as: "free.json")
        try fake.write("""
            case "$1" in
              status) cat "$DIR/status.json" ;;
              tools)
                n=$(cat "$DIR/n" 2>/dev/null || echo 0); n=$((n+1)); echo $n > "$DIR/n"
                if [ $n -le \(busyScans) ]; then cat "$DIR/busy.json"; else cat "$DIR/free.json"; fi ;;
              *) echo '{}' ;;
            esac
            """)
        return fake
    }

    @Test func aTerminalRunIsFollowedUntilItsLockIsGoneThenScannedOnce() async throws {
        let fake = try busyThenFreeWm(busyScans: 2)
        let (tools, _, _) = await opened(fake)

        await tools.followTerminalRun(every: .milliseconds(20), waitingFor: .seconds(5))

        #expect(tools.report?.busy == nil)
        #expect(fake.calls().filter { $0 == "tools|--json|" }.count == 3)
    }

    @Test func aTerminalRunThatNeverTakesTheLockStopsBeingFollowedAfterTheWait() async throws {
        let fake = try busyThenFreeWm(busyScans: 0)
        let (tools, _, _) = await opened(fake)

        await tools.followTerminalRun(every: .milliseconds(10), waitingFor: .milliseconds(60))

        #expect(tools.report?.busy == nil)
        #expect(fake.calls().filter { $0 == "tools|--json|" }.count >= 1)
    }

    @Test func aFailedCheckSaysSoInTheFooterAndASuccessClearsIt() async throws {
        let fake = try updatesWm(checkedAt: "2026-11-22T11:00:00Z")
        let (tools, _, _) = await opened(fake)
        await tools.load()
        try fake.write("echo 'usage: wm' >&2; exit 2")

        await tools.checkLatest()

        #expect(tools.updatesFooter == "Could not check for updates")
        try fake.write("""
            case "$1" in
              tools) cat "$DIR/latest.json" ;;
              *) echo '{}' ;;
            esac
            """)
        await tools.checkLatest()
        #expect(tools.updatesFooter.hasPrefix("Checked for updates at "))
    }

    @Test func aFinishedRunYieldsToANewerCheck() async throws {
        let fake = try updatesWm(checkedAt: "2026-11-22T11:00:00Z")
        let (tools, _, status) = await opened(fake)
        await tools.load()
        let runner = ActionRunner(status: status, now: { utc("2026-11-22T11:30:00Z") })
        _ = await runner.run(
            .toolsRun(tool: "uv", action: "update"), key: .tool(id: "uv", action: "update"), title: "Update uv"
        )
        #expect(tools.progress(for: "uv", runner: runner) != nil)

        await tools.checkLatest()

        // The check answered after the run ended, so its verdict shows again.
        #expect(tools.progress(for: "uv", runner: runner) == nil)
    }

    @Test func aLockThatNeverEndsIsFollowedOnlyUpToTheLimit() async throws {
        let fake = try busyThenFreeWm(busyScans: 1_000_000)
        let (tools, _, _) = await opened(fake)

        await tools.followTerminalRun(every: .milliseconds(10), waitingFor: .seconds(5), followingFor: .milliseconds(80))

        #expect(tools.report?.busy != nil)
        #expect(fake.calls().filter { $0 == "tools|--json|" }.count < 40)
    }

    @Test func aSlowStartIsWaitedForBeyondTheShortWait() async throws {
        let fake = try busyThenFreeWm(busyScans: 0)
        try fake.write("""
            case "$1" in
              status) cat "$DIR/status.json" ;;
              tools)
                n=$(cat "$DIR/n" 2>/dev/null || echo 0); n=$((n+1)); echo $n > "$DIR/n"
                if [ $n -ge 4 ] && [ $n -le 5 ]; then cat "$DIR/busy.json"; else cat "$DIR/free.json"; fi ;;
              *) echo '{}' ;;
            esac
            """)
        let (tools, _, _) = await opened(fake)

        await tools.followTerminalRun(every: .milliseconds(10), waitingFor: .seconds(5))

        // Scans 1-3 saw no lock; 4 and 5 saw it; 6 saw it gone.
        #expect(fake.calls().filter { $0 == "tools|--json|" }.count == 6)
    }

    @Test func cancellingAConfirmRemembersNoVersionAndAStartedRunDoes() async throws {
        let fake = try updatesWm(checkedAt: "2026-11-22T11:00:00Z")
        let (tools, runner, _) = await opened(fake)
        await tools.load()
        let cswap = try #require(tools.report?.tools.first { $0.id == "cswap" })

        _ = tools.step(for: cswap, action: ToolFixtures.action(cswap, "update"), runner: runner)
        #expect(tools.versionBeforeRun["cswap"] == nil)

        tools.runStarting(tool: "cswap")
        #expect(tools.versionBeforeRun["cswap"] == "0.29.0")
    }
}
