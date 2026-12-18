import Foundation
import Testing
@testable import WMKit

@MainActor
@Suite(.timeLimit(.minutes(1)))
struct JoinFlowTests {
    private let home = URL(fileURLWithPath: "/Users/owner", isDirectory: true)
    private let state = TempFolder()
    private let server = URL(string: "https://agents.murygin.app")!
    private let cancelledLine = #"{"t": "done", "ok": false, "machine_id": null, "name": null, "#
        + #""replaced_machine_id": null, "error": {"code": "cancelled", "message": "Stopped by you"}}"#

    private let expiredLine = #"{"t": "done", "ok": false, "machine_id": null, "name": null, "#
        + #""replaced_machine_id": null, "error": {"code": "join_expired", "#
        + #""message": "Nobody approved the request in time - ask again"}}"#

    /// A wm that answers status and ctl from files beside it, prints a line for install, and
    /// runs `join` as `joinBody`.
    private func fakeWm(join joinBody: String, edit: (inout [String: Any]) -> Void = { _ in }) throws -> FakeWm {
        let fake = try FakeWm("""
            case "$1" in
              status) cat "$DIR/status.json" ;;
              ctl) cat "$DIR/ctl.json" ;;
              install) echo installed ;;
              join)
            \(joinBody)
                ;;
            esac
            """)
        var status = try ContractFiles.object("wm-status-v1.json")
        edit(&status)
        try fake.answer(String(decoding: try ContractFiles.json(status), as: UTF8.self), as: "status.json")
        try fake.answer(try ContractFiles.text("wm-ctl-v1.json"), as: "ctl.json")
        return fake
    }

    /// Prints the lines of the file `name` beside the script.
    private func streaming(_ name: String, from fixture: String, in fake: FakeWm) throws {
        try fake.answer(try ContractFiles.text(fixture), as: name)
    }

    private func flow(_ fake: FakeWm, computerName: String = "MacBook") async -> (JoinFlow, StatusStore, ActionRunner) {
        let client = WmClient(wm: fake.url, home: home, user: "owner", sshAuthSock: nil, timeout: { _ in .seconds(20) })
        let status = StatusStore(stateDir: state.url, client: client, isAlive: { _ in true })
        await status.refresh()
        let runner = ActionRunner(status: status)
        let flow = JoinFlow(status: status, runner: runner, computerName: { computerName })
        flow.reset()
        return (flow, status, runner)
    }

    private func line(_ fixture: String, _ index: Int) throws -> String {
        String(decoding: try ContractFiles.lines(fixture)[index], as: UTF8.self)
    }

    @Test func theJoinFixturesDriveEditingThenWaitingThenConnected() async throws {
        // The request, then the rest once the test drops `go` beside the script.
        let fake = try fakeWm(join: """
                echo '\(try line("wm-join-v1.jsonl", 0))'
                while [ ! -f "$DIR/go" ]; do sleep 0.05; done
                tail -n +2 "$DIR/join.jsonl"
            """)
        try streaming("join.jsonl", from: "wm-join-v1.jsonl", in: fake)
        let (flow, status, runner) = await flow(fake)
        #expect(flow.state == .editing)
        #expect(flow.canAsk)

        let run = Task { await flow.ask() }
        #expect(await eventually { flow.state == .waiting(fingerprint: "BRW6-K5HH", endsAt: utc("2026-11-22T10:52:00Z"), reachable: true) })
        #expect(flow.asking)
        #expect(status.pairRunning)
        #expect(runner.lockReason == "This Mac is pairing")
        try fake.answer("", as: "go")
        await run.value

        #expect(flow.state == .connected(name: "MacBook"))
        #expect(!flow.asking)
        #expect(!status.pairRunning)
        #expect(fake.calls().contains("join|--server|https://agents.murygin.app|--name|MacBook|--json|"))
        // The follow-up of the running agent: a restart, shown in the Connection tab.
        #expect(fake.calls().contains("ctl|restart|--json|"))
        #expect(runner.progress(for: .connection)?.title == "Restart the agent")
        #expect(runner.progress(for: .connection)?.end == .done)
    }

    @Test func waitingShowsTheFingerprintAndTheEndTime() throws {
        let utcZone = TimeZone(identifier: "UTC")!
        let waiting = JoinText.waiting(name: "MacBook", endsAt: utc("2026-11-22T10:52:00Z"), timeZone: utcZone)

        #expect(waiting == "In the panel, approve \u{201C}New Mac MacBook wants to connect\u{201D} - only if it "
            + "shows the same code. This request ends at 10:52.")
        #expect(JoinText.spelled("BRW6-K5HH") == "B R W 6, K 5 H H")
        #expect(JoinState.waiting(fingerprint: "BRW6-K5HH", endsAt: Date(), reachable: true).defaultButton == .openPanel)
        #expect(JoinButton.openPanel.title == "Open Panel")
    }

    @Test func theEndTimeIsTheServersExpiresAtInLocalTime() async throws {
        let fake = try fakeWm(join: """
                echo '\(try line("wm-join-v1.jsonl", 0))'
                sleep 30
            """)
        let (flow, _, _) = await flow(fake)

        let run = Task { await flow.ask() }
        #expect(await eventually { flow.asking && flow.state != .editing })
        guard case .waiting(_, let endsAt, _) = flow.state else {
            Issue.record("expected waiting, got \(flow.state)")
            return
        }
        // The server's time, whatever this Mac's clock says now.
        #expect(endsAt == utc("2026-11-22T10:52:00Z"))
        let berlin = TimeZone(identifier: "Europe/Berlin")!
        #expect(JoinText.waiting(name: "MacBook", endsAt: endsAt, timeZone: berlin).hasSuffix("ends at 11:52."))
        flow.cancel()
        await run.value
    }

    @Test func reachableFalseShowsCannotReachTheServerStillTrying() async throws {
        let fake = try fakeWm(join: """
                echo '\(try line("wm-join-v1.jsonl", 0))'
                echo '\(try line("wm-join-v1.jsonl", 1))'
                sleep 30
            """)
        let (flow, _, _) = await flow(fake)

        let run = Task { await flow.ask() }
        #expect(await eventually {
            flow.state == .waiting(fingerprint: "BRW6-K5HH", endsAt: utc("2026-11-22T10:52:00Z"), reachable: false)
        })
        #expect(flow.requestHost == "agents.murygin.app")
        #expect(JoinText.unreachable(host: "agents.murygin.app") == "Cannot reach agents.murygin.app - still trying")
        flow.cancel()
        await run.value
    }

    @Test func deniedExpiredAndAskAgain() async throws {
        let fake = try fakeWm(join: #"cat "$DIR/join.jsonl""#)
        try streaming("join.jsonl", from: "wm-join-denied-v1.jsonl", in: fake)
        let (flow, _, _) = await flow(fake)

        await flow.ask()
        #expect(flow.state == .denied)
        #expect(flow.state.defaultButton == .done)
        #expect(JoinText.denied == "The request was denied in the panel.")

        try fake.answer(try line("wm-join-v1.jsonl", 0) + "\n" + expiredLine + "\n", as: "join.jsonl")
        await flow.ask()
        #expect(flow.state == .expired)
        #expect(flow.state.defaultButton == .askAgain)
        #expect(JoinButton.askAgain.title == "Ask Again")
        #expect(JoinText.expired == "Nobody approved the request in time.")

        try streaming("join.jsonl", from: "wm-join-v1.jsonl", in: fake)
        await flow.askAgain()
        #expect(flow.state == .connected(name: "MacBook"))
        #expect(fake.calls().filter { $0.hasPrefix("join|") }.count == 3)
    }

    @Test func joinUnsupportedOffersPairWithACodeInstead() async throws {
        let unsupported = #"{"t": "done", "ok": false, "machine_id": null, "name": null, "replaced_machine_id": null, "#
            + #""error": {"code": "join_unsupported", "message": "https://agents.murygin.app does not take "#
            + #"connect requests - pair with a code"}}"#
        let fake = try fakeWm(join: "echo '\(unsupported)'; exit 1")
        let (flow, _, _) = await flow(fake)

        await flow.ask()

        #expect(flow.state == .unsupported(
            "https://agents.murygin.app does not take connect requests - pair with a code"
        ))
        #expect(flow.state.defaultButton == .pairWithCode)
        #expect(JoinButton.pairWithCode.title == "Pair with a Code Instead…")
    }

    @Test func otherFailuresKeepTheValuesWithTheMessage() async throws {
        let fake = try fakeWm(join: #"echo '{"v":1,"ok":false,"error":{"code":"bad_server","message":"Not a server"}}'; exit 2"#)
        let (flow, _, _) = await flow(fake)
        flow.name = "Studio"

        await flow.ask()

        #expect(flow.state == .failed("Not a server"))
        #expect(flow.state.defaultButton == .askToConnect)
        #expect(flow.name == "Studio")
        #expect(flow.canAsk)
    }

    @Test func cancelSendsSigterm() async throws {
        let fake = try fakeWm(join: """
                trap 'echo got TERM >> "$DIR/signals.log"; echo '"'"'\(cancelledLine)'"'"'; exit 1' TERM
                echo '\(try line("wm-join-v1.jsonl", 0))'
                sleep 30 & wait
            """)
        let (flow, status, _) = await flow(fake)
        let run = Task { await flow.ask() }
        #expect(await eventually { if case .waiting = flow.state { true } else { false } })

        flow.cancel()
        await run.value

        #expect(fake.text("signals.log") == "got TERM\n")
        #expect(flow.state == .editing)
        #expect(!flow.asking)
        #expect(!status.pairRunning)
        #expect(!fake.calls().contains { $0.hasPrefix("ctl|") || $0.hasPrefix("install|") })
    }

    @Test func withdrawWaitsUntilTheRequestIsCancelled() async throws {
        let fake = try fakeWm(join: """
                trap 'sleep 0.3; echo '"'"'\(cancelledLine)'"'"'; exit 1' TERM
                echo '\(try line("wm-join-v1.jsonl", 0))'
                sleep 30 & wait
            """)
        let (flow, _, _) = await flow(fake)
        let run = Task { await flow.ask() }
        #expect(await eventually { flow.asking && flow.state != .editing })

        await flow.withdraw()

        #expect(!flow.asking)
        #expect(flow.state == .editing)
        await run.value
    }

    @Test func onlyTheFirstDoneLineCountsAndNothingAfterItMovesTheState() async throws {
        let fake = try fakeWm(join: #"cat "$DIR/join.jsonl""#)
        let denied = try line("wm-join-denied-v1.jsonl", 1)
        try fake.answer([try line("wm-join-v1.jsonl", 0), denied, try line("wm-join-v1.jsonl", 0),
                         try line("wm-join-v1.jsonl", 3)].joined(separator: "\n") + "\n", as: "join.jsonl")
        let (flow, _, _) = await flow(fake)

        await flow.ask()

        #expect(flow.state == .denied)
        #expect(!fake.calls().contains { $0.hasPrefix("ctl|") })
    }

    @Test func theAppsOwnTimeOutSaysSoInsteadOfStoppedByYou() async throws {
        let fake = try fakeWm(join: """
                trap 'echo '"'"'\(cancelledLine)'"'"'; exit 1' TERM
                echo '\(try line("wm-join-v1.jsonl", 0))'
                sleep 30 & wait
            """)
        let client = WmClient(wm: fake.url, home: home, user: "owner", sshAuthSock: nil, timeout: { command in
            // Only the join runs against the clock; a loaded machine must not time out the rest.
            if case .join = command { .seconds(3) } else { .seconds(30) }
        })
        let status = StatusStore(stateDir: state.url, client: client, isAlive: { _ in true })
        await status.refresh()
        let flow = JoinFlow(status: status, runner: ActionRunner(status: status), computerName: { "MacBook" })
        flow.reset()

        await flow.ask()

        #expect(flow.state == .failed("mooring did not answer in 3 s"))
    }

    @Test func askAgainWaitsWhileAnotherActionHoldsTheAgent() async throws {
        let fake = try fakeWm(join: #"cat "$DIR/join.jsonl""#)
        try fake.answer(try line("wm-join-v1.jsonl", 0) + "\n" + expiredLine + "\n", as: "join.jsonl")
        let (flow, status, runner) = await flow(fake)
        await flow.ask()
        #expect(flow.state == .expired)
        #expect(flow.canAskAgain)
        try fake.write("""
            case "$1" in
              status) cat "$DIR/status.json" ;;
              install) sleep 1; echo installed ;;
              join) cat "$DIR/join.jsonl" ;;
            esac
            """)

        let install = Task { await runner.run(.install(watchdog: true), key: .agent(.repair), title: "Repair the install") }
        #expect(await eventually { runner.isBusy })
        #expect(!flow.canAskAgain)
        await flow.askAgain()

        #expect(fake.calls().filter { $0.hasPrefix("join|") }.count == 1)
        #expect(flow.state == .expired)
        _ = await install.value
        #expect(!status.pairRunning)
        #expect(flow.canAskAgain)
    }

    @Test func aCancelThatMeetsTheApprovalStillConnectsAndRestarts() async throws {
        let fake = try fakeWm(join: """
                trap 'echo '"'"'\(try line("wm-join-v1.jsonl", 3))'"'"'; exit 0' TERM
                echo '\(try line("wm-join-v1.jsonl", 0))'
                sleep 30 & wait
            """)
        let (flow, _, runner) = await flow(fake)
        let run = Task { await flow.ask() }
        #expect(await eventually { if case .waiting = flow.state { true } else { false } })

        await flow.withdraw()

        #expect(flow.state == .connected(name: "MacBook"))
        // The quit path waits for the restart too, so the agent never keeps the old pairing.
        #expect(fake.calls().contains("ctl|restart|--json|"))
        #expect(runner.progress(for: .connection)?.end == .done)
        #expect(!flow.isRunning)
        await run.value
    }

    @Test func eachOutcomeIsAnnouncedOnce() {
        let waiting = JoinState.waiting(fingerprint: "BRW6-K5HH", endsAt: Date(), reachable: true)
        let lost = JoinState.waiting(fingerprint: "BRW6-K5HH", endsAt: Date(), reachable: false)
        let host = "agents.murygin.app"

        #expect(JoinText.announcement(from: .editing, to: waiting, host: host) == "Code B R W 6, K 5 H H")
        #expect(JoinText.announcement(from: waiting, to: lost, host: host)
            == "Cannot reach agents.murygin.app - still trying")
        #expect(JoinText.announcement(from: lost, to: waiting, host: host) == nil)
        #expect(JoinText.announcement(from: waiting, to: .connected(name: "MacBook"), host: host)
            == "Connected as MacBook")
        #expect(JoinText.announcement(from: waiting, to: .denied, host: host) == JoinText.denied)
        #expect(JoinText.announcement(from: waiting, to: .expired, host: host) == JoinText.expired)
        #expect(JoinText.announcement(from: .editing, to: .failed("Not a server"), host: host) == "Not a server")
        #expect(JoinText.announcement(from: waiting, to: .editing, host: host) == nil)
    }

    @Test func theFollowUpIsInstallWithTheLauncherChoiceWhenTheAgentPlistIsMissingElseRestartOrStart() throws {
        let launcher = URL(fileURLWithPath: "/Applications/Mooring.app/Contents/MacOS/agent-launcher")
        let stopped = try ContractFiles.decode(JobState.self, "wm-status-v1.json") {
            $0 = ($0["jobs"] as! [String: Any])["agent"] as! [String: Any]
            $0["running"] = false
            $0["loaded"] = false
        }
        let running = try ContractFiles.decode(JobState.self, "wm-status-v1.json") {
            $0 = ($0["jobs"] as! [String: Any])["agent"] as! [String: Any]
        }
        let noPlist = try ContractFiles.decode(JobState.self, "wm-status-v1.json") {
            $0 = ($0["jobs"] as! [String: Any])["agent"] as! [String: Any]
            $0["plist"] = false
        }

        #expect(ConnectFollowUp.next(jobs: noPlist, running: false, launcher: .use(launcher))
            == .install(watchdog: true, launcher: .use(launcher)))
        #expect(ConnectFollowUp.next(jobs: nil, running: false, launcher: .noLauncher)
            == .install(watchdog: true, launcher: .noLauncher))
        #expect(ConnectFollowUp.next(jobs: running, running: true, launcher: .keep) == .ctl(.restart))
        #expect(ConnectFollowUp.next(jobs: stopped, running: false, launcher: .keep) == .ctl(.start))
    }

    @Test func aMacWithoutLaunchAgentsInstallsThemAfterConnecting() async throws {
        let fake = try fakeWm(join: #"cat "$DIR/join.jsonl""#) {
            var jobs = $0["jobs"] as! [String: [String: Any]]
            jobs["agent"]?["plist"] = false
            jobs["agent"]?["running"] = false
            $0["jobs"] = jobs
            $0["paired"] = false
            $0["machine_id"] = NSNull()
        }
        try streaming("join.jsonl", from: "wm-join-v1.jsonl", in: fake)
        let (flow, _, runner) = await flow(fake)
        #expect(flow.followUp == .install(watchdog: true))

        await flow.ask()

        #expect(fake.calls().contains("install|--watchdog|"))
        #expect(runner.progress(for: .connection)?.title == "Install the LaunchAgents")
    }

    @Test func aBlockedMacConnectsWithoutStartingTheAgent() async throws {
        let fake = try fakeWm(join: #"cat "$DIR/join.jsonl""#) {
            var jobs = $0["jobs"] as! [String: [String: Any]]
            jobs["agent"]?["loaded"] = false
            jobs["agent"]?["running"] = false
            jobs["agent"]?["pid"] = NSNull()
            $0["jobs"] = jobs
        }
        try streaming("join.jsonl", from: "wm-join-v1.jsonl", in: fake)
        let client = WmClient(wm: fake.url, home: home, user: "owner", sshAuthSock: nil, timeout: { _ in .seconds(20) })
        let status = StatusStore(stateDir: state.url, client: client, isAlive: { _ in true })
        await status.refresh()
        let runner = ActionRunner(status: status)
        let flow = JoinFlow(status: status, runner: runner, computerName: { "MacBook" }, blocked: { true })
        flow.reset()
        #expect(flow.followUp == nil)

        await flow.ask()

        #expect(flow.state == .connected(name: "MacBook"))
        #expect(flow.followUpBlocked)
        #expect(!fake.calls().contains { $0.hasPrefix("ctl|") || $0.hasPrefix("install|") })
        #expect(runner.progress(for: .connection) == nil)
    }

    @Test func connectAgainShowsTheWarningFirst() async throws {
        let (paired, _, _) = await flow(try fakeWm(join: "exit 1"))
        let (notPaired, _, _) = await flow(try fakeWm(join: "exit 1") {
            $0["paired"] = false
            $0["machine_id"] = NSNull()
        })

        #expect(paired.warning == "This Mac is connected as machine 3. Connecting again makes it the machine "
            + "you approve; the old entry stays in the panel until you remove it there.")
        #expect(notPaired.warning == nil)
        #expect(ConnectOffer.evaluate(try wmStatus("wm-status-v1.json")) == .connectAgain)
        #expect(ConnectOffer.connectAgain.title == "Connect Again…")
        #expect(ConnectOffer.connect.title == "Connect…")
    }

    @Test func theNameIsPrefilledWithTheComputerName() async throws {
        let (flow, _, _) = await flow(try fakeWm(join: "exit 1"), computerName: "Alex's MacBook Pro")

        #expect(flow.name == "Alex's MacBook Pro")
        flow.name = "Studio"
        flow.usesOtherServer = true
        flow.reset()
        #expect(flow.name == "Alex's MacBook Pro")
        #expect(!flow.usesOtherServer)
        #expect(flow.server == server)
    }

    @Test func agent05OffersOnlyPairWithACode() throws {
        let old = try wmStatus("wm-status-0.5-v1.json")

        #expect(ConnectOffer.evaluate(old) == .code)
        #expect(ConnectOffer.code.title == "Pair with a Code…")
        #expect(ConnectOffer.evaluate(nil) == .code)
        #expect(SetupPairing.of(Capabilities.from(old)) == .code)
        #expect(SetupPairing.of(Capabilities.from(try wmStatus("wm-status-v1.json"))) == .connect)
    }

    private func wmStatus(_ name: String) throws -> WmStatus {
        try ContractDecoder.make().decode(WmStatus.self, from: ContractFiles.data(name))
    }
}
