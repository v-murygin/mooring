import Foundation
import Testing
@testable import WMKit

@MainActor
@Suite(.timeLimit(.minutes(1)))
struct AccountSwitcherTests {
    private let home = URL(fileURLWithPath: "/Users/owner", isDirectory: true)
    private let state = TempFolder()

    private final class Clock: @unchecked Sendable {
        var date = utc("2026-11-22T15:43:00Z")
    }

    private func switcher(_ fake: FakeWm, clock: Clock = Clock(), active: Int = 2) throws
        -> (AccountSwitcher, StatusStore)
    {
        var file = try ContractFiles.object("status-v1.json")
        file["accounts"] = [
            "read_at": "2026-11-22T15:42:00Z", "active": active, "auto_running": false,
            "accounts": [1, 2].map { number in
                ["number": number, "email": NSNull(), "alias": number == 1 ? "work" : "home",
                 "active": number == active, "usage": NSNull(), "login_expires_at": NSNull()] as [String: Any]
            },
        ]
        try ContractFiles.json(file).write(to: state.file("status.json"))
        let client = WmClient(
            wm: fake.url, home: home, user: "owner", sshAuthSock: nil, timeout: { _ in .seconds(8) }
        )
        let status = StatusStore(stateDir: state.url, client: client, isAlive: { _ in true })
        return (AccountSwitcher(status: status, now: { clock.date }), status)
    }

    private func wm(_ accountsBody: String) throws -> FakeWm {
        try FakeWm("""
            case "$1" in
              accounts) \(accountsBody) ;;
              *) echo '{}' ;;
            esac
            """)
    }

    private func switchCalls(_ fake: FakeWm) -> [String] {
        fake.calls().filter { $0.hasPrefix("accounts|switch|") }
    }

    @Test func theHeaderReadsSwitchingToTheNameWhileItRuns() async throws {
        let fake = try wm("sleep 1; echo '{\"v\":1,\"ok\":true,\"account\":1,\"changed\":true}'")
        let (switcher, status) = try switcher(fake)
        await status.refresh()
        #expect(switcher.headerLine == nil)

        let run = Task { await switcher.switchTo(number: 1, name: "work") }

        #expect(await eventually { switcher.headerLine == "Switching to work" })
        await run.value
        #expect(switcher.recentFailure == nil)
        #expect(switchCalls(fake) == ["accounts|switch|1|--json|"])
    }

    @Test func theHeaderStaysUntilTheStatusShowsTheNewActiveAccountOrTwentySecondsPass() async throws {
        let fake = try wm("echo '{\"v\":1,\"ok\":true,\"account\":1,\"changed\":true}'")
        let clock = Clock()
        let (switcher, status) = try switcher(fake, clock: clock, active: 2)
        await status.refresh()

        await switcher.switchTo(number: 1, name: "work")

        #expect(switcher.headerLine == "Switching to work")
        clock.date = clock.date.addingTimeInterval(19)
        #expect(switcher.headerLine == "Switching to work")
        clock.date = clock.date.addingTimeInterval(2)
        #expect(switcher.headerLine == nil)
    }

    @Test func theHeaderClearsWhenTheStatusCarriesTheNewActiveAccount() async throws {
        let fake = try wm("echo '{\"v\":1,\"ok\":true,\"account\":1,\"changed\":true}'")
        let (switcher, status) = try switcher(fake, active: 2)
        await status.refresh()
        await switcher.switchTo(number: 1, name: "work")
        #expect(switcher.headerLine != nil)

        _ = try self.switcher(fake, active: 1)
        await status.refresh()

        #expect(switcher.headerLine == nil)
    }

    @Test func aMissingWmShowsAFailureInsteadOfNothing() async throws {
        let status = StatusStore(stateDir: state.url, client: nil, isAlive: { _ in true })
        try ContractFiles.json(try {
            var file = try ContractFiles.object("status-v1.json")
            file["accounts"] = ["read_at": NSNull(), "active": 2, "auto_running": false, "accounts": [
                ["number": 1, "email": NSNull(), "alias": "work", "active": false, "usage": NSNull(),
                 "login_expires_at": NSNull()] as [String: Any],
            ]]
            return file
        }()).write(to: state.file("status.json"))
        await status.refresh()
        let switcher = AccountSwitcher(status: status)

        await switcher.switchTo(number: 1, name: "work")

        #expect(switcher.recentFailure == "Switch failed: tether was not found")
        #expect(switcher.headerLine == nil)
    }

    @Test func everyOtherActionOnTheAgentWaitsWhileASwitchRuns() async throws {
        let fake = try wm("sleep 1; echo '{\"v\":1,\"ok\":true,\"account\":1,\"changed\":true}'")
        let (switcher, status) = try switcher(fake)
        let runner = ActionRunner(status: status)
        await status.refresh()
        #expect(!runner.actionsLocked)

        let run = Task { await switcher.switchTo(number: 1, name: "work") }

        #expect(await eventually { runner.actionsLocked })
        #expect(runner.lockReason == "An account switch is running")
        let refused = await runner.run(.install(watchdog: true), key: .agent(.repair), title: "Repair")
        #expect(refused.refused)
        await run.value
        #expect(!runner.actionsLocked)
    }

    @Test func aFailedSwitchReleasesTheLockToo() async throws {
        let fake = try wm("echo '{\"v\":1,\"ok\":false,\"error\":{\"code\":\"switch_failed\",\"message\":\"x\"}}'; exit 1")
        let (switcher, status) = try switcher(fake)
        await status.refresh()

        await switcher.switchTo(number: 1, name: "work")

        #expect(!ActionRunner(status: status).actionsLocked)
    }

    @Test func aFailureBecomesSwitchFailedWithTheMessageForFiveMinutes() async throws {
        let fake = try wm(
            "echo '{\"v\":1,\"ok\":false,\"error\":{\"code\":\"switch_failed\",\"message\":\"cswap exited 1\"}}'; exit 1"
        )
        let clock = Clock()
        let (switcher, status) = try switcher(fake, clock: clock)
        await status.refresh()

        await switcher.switchTo(number: 1, name: "work")

        #expect(switcher.recentFailure == "Switch failed: cswap exited 1")
        clock.date = clock.date.addingTimeInterval(299)
        #expect(switcher.recentFailure == "Switch failed: cswap exited 1")
        clock.date = clock.date.addingTimeInterval(2)
        #expect(switcher.recentFailure == nil)
    }

    @Test func choosingTheActiveAccountDoesNothing() async throws {
        let fake = try wm("echo '{\"v\":1,\"ok\":true,\"account\":2,\"changed\":false}'")
        let (switcher, status) = try switcher(fake, active: 2)
        await status.refresh()

        await switcher.switchTo(number: 2, name: "home")

        #expect(switchCalls(fake).isEmpty)
        #expect(switcher.headerLine == nil)
        #expect(switcher.recentFailure == nil)
    }

    @Test func aSecondChoiceWhileOneRunsIsIgnored() async throws {
        let fake = try wm("sleep 1; echo '{\"v\":1,\"ok\":true,\"account\":1,\"changed\":true}'")
        let (switcher, status) = try switcher(fake)
        await status.refresh()

        let first = Task { await switcher.switchTo(number: 1, name: "work") }
        #expect(await eventually { switcher.headerLine != nil })
        await switcher.switchTo(number: 1, name: "work")
        await first.value

        #expect(switchCalls(fake).count == 1)
    }

    @Test func aNewFailureReplacesTheOldOneAndASuccessClearsIt() async throws {
        let fake = try wm("""
            if [ -f "$DIR/ok" ]; then echo '{"v":1,"ok":true,"account":1,"changed":true}'
            else echo '{"v":1,"ok":false,"error":{"code":"bad_account","message":"No account 1"}}'; exit 1; fi
            """)
        let (switcher, status) = try switcher(fake)
        await status.refresh()
        await switcher.switchTo(number: 1, name: "work")
        #expect(switcher.recentFailure == "Switch failed: No account 1")

        try "".write(to: fake.folder.file("ok"), atomically: true, encoding: .utf8)
        await switcher.switchTo(number: 1, name: "work")

        #expect(switcher.recentFailure == nil)
    }
}
