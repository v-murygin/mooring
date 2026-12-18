import Foundation
import Testing
@testable import WMKit

@MainActor
@Suite(.timeLimit(.minutes(1)))
struct PairFlowTests {
    private let home = URL(fileURLWithPath: "/Users/owner", isDirectory: true)
    private let state = TempFolder()
    private let link = URL(string: "wm-murygin://pair?server=https%3A%2F%2Fagents.murygin.app&code=abcd2345")!
    private let secondLink =
        URL(string: "wm-murygin://pair?server=https%3A%2F%2Fagents.murygin.app&code=XYZW6789")!

    /// A wm that answers status, pair and ctl from files beside it, and prints a line for install.
    private func fakeWm(paired: Bool = true, pairExit: Int32 = 0) throws -> FakeWm {
        let fake = try FakeWm("""
            case "$1" in
              status) cat "$DIR/status.json" ;;
              pair) cat "$DIR/pair.json"; exit \(pairExit) ;;
              ctl) cat "$DIR/ctl.json" ;;
              install) echo installed ;;
            esac
            """)
        var status = try ContractFiles.object("wm-status-v1.json")
        status["paired"] = paired
        try fake.answer(String(decoding: try ContractFiles.json(status), as: UTF8.self), as: "status.json")
        try fake.answer(try ContractFiles.text("wm-pair-v1.json"), as: "pair.json")
        try fake.answer(try ContractFiles.text("wm-ctl-v1.json"), as: "ctl.json")
        return fake
    }

    private func client(_ fake: FakeWm) -> WmClient {
        WmClient(wm: fake.url, home: home, user: "owner", sshAuthSock: nil, timeout: { _ in .seconds(8) })
    }

    private func flow(_ fake: FakeWm) async -> (PairFlow, StatusStore, ActionRunner) {
        let status = StatusStore(stateDir: state.url, client: client(fake), isAlive: { _ in true })
        await status.refresh()
        let runner = ActionRunner(status: status)
        return (PairFlow(status: status, runner: runner), status, runner)
    }

    private func pairCalls(_ fake: FakeWm) -> [String] {
        fake.calls().filter { $0.hasPrefix("pair|") }
    }

    @Test func linkFillsTheSheetAndNeverPairs() async throws {
        let fake = try fakeWm()
        let (flow, _, _) = await flow(fake)

        flow.receive(link)
        try await Task.sleep(for: .milliseconds(300))

        #expect(flow.fromLink)
        #expect(flow.code == "ABCD2345")
        #expect(flow.draft == PairDraft(server: AppIdentity.builtInServer, code: "ABCD2345"))
        #expect(flow.title == "Pair this Mac with agents.murygin.app?")
        #expect(flow.canPair)
        #expect(pairCalls(fake).isEmpty)

        let result = await flow.pair()

        #expect(result.ok)
        #expect(pairCalls(fake) == ["pair|ABCD2345|--server|https://agents.murygin.app|--json|"])
    }

    @Test func aMooringLinkFillsTheSheetAndNeverPairs() async throws {
        let fake = try fakeWm()
        let (flow, _, _) = await flow(fake)

        flow.receive(URL(string: "mooring://pair?server=https%3A%2F%2Fagents.murygin.app&code=abcd2345")!)
        try await Task.sleep(for: .milliseconds(300))

        #expect(flow.fromLink)
        #expect(flow.linkRefusal == nil)
        #expect(flow.draft == PairDraft(server: AppIdentity.builtInServer, code: "ABCD2345"))
        #expect(pairCalls(fake).isEmpty)
    }

    @Test func aSecondLinkReplacesTheValues() async throws {
        let (flow, _, _) = await flow(try fakeWm())
        flow.usesOtherServer = true
        flow.otherServer = "https://staging.example.com"
        flow.receive(link)

        flow.receive(secondLink)

        #expect(flow.code == "XYZW6789")
        #expect(!flow.usesOtherServer)
        #expect(flow.draft == PairDraft(server: AppIdentity.builtInServer, code: "XYZW6789"))
    }

    @Test func aRefusedLinkFillsNothing() async throws {
        let (flow, _, _) = await flow(try fakeWm())
        flow.receive(link)

        flow.receive(URL(string: "wm-murygin://pair?server=https%3A%2F%2Fevil.example.com&code=XYZW6789")!)

        #expect(flow.linkRefusal == .anotherServer(host: "evil.example.com"))
        #expect(flow.code == "ABCD2345")
        flow.receive(secondLink)
        #expect(flow.linkRefusal == nil)
    }

    @Test func withoutWmTheCodeIsKeptAndPairWaits() async throws {
        let fake = try fakeWm()
        let installed = Installed()
        let wm = client(fake)
        let status = StatusStore(
            stateDir: state.url, client: nil, isAlive: { _ in true },
            relocate: { installed.done ? wm : nil }
        )
        await status.refresh()
        let flow = PairFlow(status: status, runner: ActionRunner(status: status), recheck: .milliseconds(50))
        flow.receive(link)

        #expect(flow.waitingForWm)
        #expect(!flow.canPair)
        #expect(flow.blocker == "Install the agent first: copy the install line from the same panel dialog")
        #expect(flow.code == "ABCD2345")
        let refused = await flow.pair()
        #expect(!refused.ok)
        #expect(fake.calls().isEmpty)

        let watch = Task { await flow.watchForWm() }
        installed.done = true
        #expect(await eventually { flow.canPair })
        await watch.value
        #expect(flow.code == "ABCD2345")
    }

    @Test func theCodeIsNeverWrittenToDefaults() async throws {
        let fake = try fakeWm()
        let (flow, _, runner) = await flow(fake)
        let defaults = ThrowawayDefaults()
        _ = Preferences(defaults: defaults.defaults)

        flow.receive(link)
        _ = await flow.pair()
        flow.reset()

        for domain in [UserDefaults.standard, defaults.defaults].map({ $0.dictionaryRepresentation() }) {
            #expect(!domain.values.contains { "\($0)".contains("ABCD2345") })
        }
        #expect(flow.code.isEmpty)
        #expect(runner.progress(for: .connection) == nil)
    }

    @Test func aPairingTheServerRefusesKeepsTheSheetWithItsMessage() async throws {
        let fake = try fakeWm(pairExit: 1)
        let refused = "https://agents.murygin.app refused the pairing (HTTP 403): Pair code not valid"
        let answer = #"{"v":1,"ok":false,"error":{"code":"refused","message":"\#(refused)"}}"#
        try fake.answer(answer, as: "pair.json")
        let (flow, _, _) = await flow(fake)
        flow.receive(link)

        let result = await flow.pair()

        #expect(!result.ok)
        #expect(flow.failure == refused)
        #expect(flow.paired == nil)
        #expect(flow.code == "ABCD2345")
    }

    @Test func afterPairingTheRunningAgentRestarts() async throws {
        let fake = try fakeWm()
        let (flow, _, runner) = await flow(fake)
        flow.receive(link)
        _ = await flow.pair()

        #expect(flow.paired?.machineId == 5)
        #expect(flow.followUp == .ctl(.restart))
        let result = await flow.runFollowUp()

        #expect(result.ok)
        #expect(fake.calls().contains("ctl|restart|--json|"))
        #expect(runner.progress(for: .connection)?.title == "Restart the agent")
        #expect(runner.progress(for: .connection)?.end == .done)
    }

    @Test func aPairingOnItsWayLocksEveryOtherAction() async throws {
        let fake = try fakeWm()
        try fake.write("""
            case "$1" in
              status) cat "$DIR/status.json" ;;
              pair) sleep 1; cat "$DIR/pair.json" ;;
              *) echo '{}' ;;
            esac
            """)
        let (flow, status, runner) = await flow(fake)
        flow.receive(link)
        #expect(!runner.actionsLocked)

        let pairing = Task { await flow.pair() }
        #expect(await eventually { status.pairRunning })
        #expect(runner.actionsLocked)
        #expect(flow.pairing)
        #expect(!flow.canPair)
        let refused = await runner.run(.install(watchdog: true), key: .agent(.repair), title: "Repair the install")
        #expect(refused.message == "This Mac is pairing")
        #expect(fake.calls().filter { $0.hasPrefix("install|") }.isEmpty)

        #expect(await pairing.value.ok)
        #expect(!status.pairRunning)
        #expect(!runner.actionsLocked)
    }

    @Test func aLinkBeforeWmFirstAnswersStillEndsInTheWarning() async throws {
        let fake = try fakeWm(paired: true)
        let status = StatusStore(stateDir: state.url, client: client(fake), isAlive: { _ in true })
        let flow = PairFlow(status: status, runner: ActionRunner(status: status))
        flow.receive(link)
        #expect(status.wm == nil)
        #expect(flow.warning == nil)

        #expect(await flow.start() == .warning)
        #expect(flow.startWarning == flow.warning)
        #expect(flow.code == "ABCD2345")
        #expect(fake.calls().filter { $0.hasPrefix("pair|") }.isEmpty)
    }

    @Test func aLinkWhoseFirstStatusFailsStillWarnsBeforeTheSheet() async throws {
        let fake = try FakeWm(#"case "$1" in status) sleep 3 ;; esac"#)
        let quick = WmClient(wm: fake.url, home: home, user: "owner", sshAuthSock: nil, timeout: { _ in .seconds(1) })
        let status = StatusStore(stateDir: state.url, client: quick, isAlive: { _ in true })
        let flow = PairFlow(status: status, runner: ActionRunner(status: status))
        flow.receive(link)

        #expect(await flow.start() == .warning)
        #expect(status.wm == nil)
        #expect(flow.startWarning == PairFlow.mayBePairedWarning)
        #expect(pairCalls(fake).isEmpty)
    }

    @Test func aMacThatIsNotPairedGoesStraightToTheSheet() async throws {
        let (flow, _, _) = await flow(try fakeWm(paired: false))

        #expect(await flow.start() == .sheet)
    }

    @Test func thePairAgainWarningShowsOnlyWhenPaired() async throws {
        let (paired, _, _) = await flow(try fakeWm(paired: true))
        let (notPaired, _, _) = await flow(try fakeWm(paired: false))

        #expect(paired.warning == "This Mac is paired as machine 3. A new code pairs it as the machine you "
            + "created in the panel; the old entry stays in the panel until you remove it there.")
        #expect(notPaired.warning == nil)
    }

    @Test func aTypedCodeIsCheckedBeforePairIsOn() async throws {
        let (flow, _, _) = await flow(try fakeWm())

        flow.code = "abcd"
        #expect(!flow.canPair)
        flow.code = "abcd2345"
        #expect(flow.canPair)
        #expect(flow.title == "Pair this Mac again")
        flow.usesOtherServer = true
        flow.otherServer = "not a server"
        #expect(!flow.canPair)
        flow.otherServer = "http://127.0.0.1:8080"
        #expect(flow.draft?.server.absoluteString == "http://127.0.0.1:8080")
    }
}

@MainActor
private final class Installed {
    var done = false
}
