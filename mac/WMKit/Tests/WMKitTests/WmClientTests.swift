import Darwin
import Foundation
import Testing
import WMKit

@Suite(.timeLimit(.minutes(1)))
struct WmClientTests {
    private let home = URL(fileURLWithPath: "/Users/owner", isDirectory: true)

    private func client(
        _ fake: FakeWm,
        sshAuthSock: String? = nil,
        maxOutputBytes: Int = 8 << 20,
        killGrace: Duration = WmClient.killGrace,
        timeout: (@Sendable (WmCommand) -> Duration)? = nil
    ) -> WmClient {
        WmClient(
            wm: fake.url, home: home, user: "owner", sshAuthSock: sshAuthSock,
            maxOutputBytes: maxOutputBytes, killGrace: killGrace, timeout: timeout
        )
    }

    private func waitForFile(_ url: URL) async -> Bool {
        for _ in 0..<150 {
            if FileManager.default.fileExists(atPath: url.path) { return true }
            try? await Task.sleep(for: .milliseconds(20))
        }
        return false
    }

    /// Waits for `run`; past `limit` the test kills the fake itself, so a client that never
    /// kills fails the test instead of hanging it.
    private func outcome(
        of run: Task<WmOutcome, Never>, killing fake: FakeWm, after limit: Duration
    ) async -> WmOutcome {
        let backstop = Task.detached {
            try? await Task.sleep(for: limit)
            guard !Task.isCancelled,
                  let text = fake.text("pid")?.trimmingCharacters(in: .whitespacesAndNewlines),
                  let pid = pid_t(text) else { return }
            kill(pid, SIGKILL)
        }
        let outcome = await run.value
        backstop.cancel()
        return outcome
    }

    private func eventuallyStopped(_ pidFile: String?) async -> Bool {
        for _ in 0..<100 {
            if !isRunning(pidFile) { return true }
            try? await Task.sleep(for: .milliseconds(20))
        }
        return false
    }

    private func isRunning(_ pidFile: String?) -> Bool {
        guard let text = pidFile?.trimmingCharacters(in: .whitespacesAndNewlines),
              let pid = pid_t(text) else { return false }
        return kill(pid, 0) == 0
    }

    @Test func aCannedJsonAnswerDecodes() async throws {
        let fake = try FakeWm(answering: ContractFiles.text("wm-status-v1.json"))

        let outcome = await client(fake).run(.status)

        guard case .ok(let status) = outcome.reply(WmStatus.self) else {
            Issue.record("expected a status, got \(outcome)")
            return
        }
        #expect(status.wmVersion == "0.5.0")
        #expect(fake.calls() == ["status|--json|"])
    }

    @Test func jsonLinesStreamInOrder() async throws {
        let fake = try FakeWm("""
            while IFS= read -r line; do echo "$line"; sleep 0.05; done < "$DIR/answer.jsonl"
            echo "not a JSON line"
            exit 1
            """)
        try fake.answer(ContractFiles.text("wm-tools-run-v1.jsonl"), as: "answer.jsonl")

        var items: [WmStreamItem] = []
        for await item in client(fake).stream(.toolsRun(tool: "claude", action: "install")) {
            items.append(item)
        }

        let expected = try ContractFiles.lines("wm-tools-run-v1.jsonl").map {
            WmStreamItem.event(try ContractDecoder.make().decode(ToolRunEvent.self, from: $0))
        }
        #expect(Array(items.prefix(4)) == expected)
        #expect(items.dropFirst(4).first == .text("not a JSON line"))
        guard case .end(.answer(_, exit: 1)) = items.last, items.count == 6 else {
            Issue.record("expected the end with exit 1, got \(items)")
            return
        }
        #expect(fake.calls() == ["tools|run|claude|install|--json|"])
    }

    @Test func joinLinesStreamAsJoinEventsWithTheirMachine() async throws {
        let fake = try FakeWm(#"cat "$DIR/answer.jsonl""#)
        try fake.answer(ContractFiles.text("wm-join-v1.jsonl"), as: "answer.jsonl")
        let join = WmCommand.join(server: URL(string: "https://agents.murygin.app")!, name: "MacBook")

        var items: [WmStreamItem] = []
        for await item in client(fake).stream(join) {
            items.append(item)
        }

        #expect(items.count == 5)
        #expect(items.dropFirst(1).first == .join(.waiting(reachable: false)))
        #expect(items.dropFirst(3).first == .join(.done(ok: true, machineID: 3, name: "MacBook", error: nil)))
        guard case .join(.request(_, let fingerprint, _, _)) = items.first else {
            Issue.record("expected the request line first, got \(items)")
            return
        }
        #expect(fingerprint == "BRW6-K5HH")
    }

    @Test func usageExitMeansPreContractAgent() async throws {
        let fake = try FakeWm("echo 'usage: wm <command> [args]' >&2\nexit 2")
        let wm = client(fake)

        #expect(await wm.run(.status) == .preContract)
        #expect(await wm.run(.doctor) == .usage("usage: wm <command> [args]"))
    }

    @Test func busyExit4CarriesTheFailure() async throws {
        let fake = try FakeWm(answering: ContractFiles.text("wm-failure-v1.json"), exit: 4)

        let outcome = await client(fake).run(.ctl(.restart))

        guard case .answer(_, exit: 4) = outcome else {
            Issue.record("expected exit 4, got \(outcome)")
            return
        }
        #expect(outcome.reply(CtlAnswer.self) == .failed(WmFailure(
            code: "busy", message: "Another tether action is running: restart since 05:01"
        )))
    }

    @Test func aHangTimesOutAndIsKilled() async throws {
        let fake = try FakeWm("""
            trap '' TERM
            echo $$ > "$DIR/pid"
            while :; do sleep 0.1; done
            """)
        let wm = client(fake, killGrace: .milliseconds(300), timeout: { _ in .milliseconds(400) })

        let started = ContinuousClock.now
        let outcome = await outcome(of: Task { await wm.run(.status) }, killing: fake, after: .seconds(4))

        guard case .timedOut = outcome else {
            Issue.record("expected a time-out, got \(outcome)")
            return
        }
        #expect(ContinuousClock.now - started < .seconds(3))
        #expect(!isRunning(fake.text("pid")))
        #expect(WmCommand.status.timeout == .seconds(10))
        #expect(WmOutcome.timedOut(10).problem == "tether did not answer in 10 s")
    }

    @Test func hugeOutputIsMalformedNotACrash() async throws {
        let huge = try FakeWm("head -c 1000000 /dev/zero | tr '\\0' 'a'")
        let text = try FakeWm("echo 'Traceback: something broke'\nexit 1")
        let empty = try FakeWm("exit 1")

        let tooBig = await client(huge, maxOutputBytes: 1 << 16).run(.status)
        let notJSON = await client(text).run(.doctor)
        let nothing = await client(empty).run(.configGet)

        for outcome in [tooBig, notJSON, nothing] {
            guard case .malformed = outcome else {
                Issue.record("expected malformed, got \(outcome)")
                continue
            }
        }
        #expect(WmClient.defaultMaxOutputBytes == 8 << 20)
    }

    @Test func twoStatusCallsInFlightJoin() async throws {
        let fake = try FakeWm("sleep 0.5\ncat \"$DIR/answer.json\"")
        try fake.answer(ContractFiles.text("wm-status-v1.json"))
        let wm = client(fake)

        async let first = wm.run(.status)
        async let second = wm.run(.status)
        async let doctor = wm.run(.doctor)
        let (a, b, _) = await (first, second, doctor)

        #expect(a == b)
        guard case .ok = a.reply(WmStatus.self) else {
            Issue.record("expected a status, got \(a)")
            return
        }
        #expect(fake.calls().filter { $0 == "status|--json|" }.count == 1)
        #expect(fake.calls().count == 2)
    }

    @Test func aFreshCallNeverJoinsOneAlreadyRunningAndLaterCallsJoinIt() async throws {
        // Each call answers with its own number, once the test lets it go.
        let fake = try FakeWm("""
            N=$(grep -c . "$DIR/calls.log")
            touch "$DIR/started-$N"
            while [ ! -f "$DIR/release-$N" ]; do sleep 0.02; done
            echo "{\\"v\\": 1, \\"ok\\": true, \\"call\\": $N}"
            """)
        let wm = client(fake)
        func gate(_ name: String) -> URL { fake.folder.file(name) }

        async let early = wm.run(.status)
        #expect(await waitForFile(gate("started-1")))
        async let fresh = wm.run(.status, fresh: true)
        #expect(await waitForFile(gate("started-2")))
        // Both calls are blocked: the fresh one is the call in flight, and it is joined.
        async let late = wm.run(.status)
        FileManager.default.createFile(atPath: gate("release-1").path, contents: nil)
        // `late` has no process of its own to wait for; a join that failed would spawn call 3.
        try await Task.sleep(for: .milliseconds(300))
        FileManager.default.createFile(atPath: gate("release-2").path, contents: nil)
        let (first, second, third) = await (early, fresh, late)

        func call(_ outcome: WmOutcome) -> String? {
            guard case .answer(let data, _) = outcome else { return nil }
            return String(decoding: data, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
        }
        #expect(call(first) == #"{"v": 1, "ok": true, "call": 1}"#)
        #expect(call(second) == #"{"v": 1, "ok": true, "call": 2}"#)
        #expect(call(third) == call(second))
        #expect(fake.calls().count == 2)
    }

    @Test func droppingAStreamStopsItsChild() async throws {
        let fake = try FakeWm("""
            echo $$ > "$DIR/pid"
            echo '{"t": "line", "text": "working"}'
            while :; do sleep 0.1; done
            """)
        let wm = client(fake)

        for await item in wm.stream(.toolsRun(tool: "uv", action: "update")) {
            #expect(item == .event(.line("working")))
            break
        }

        #expect(await eventuallyStopped(fake.text("pid")))
    }

    @Test func envIsHomeUserLangPathAndSshAuthSockOnly() async throws {
        setenv("WM_LEAK_CHECK", "1", 1)
        defer { unsetenv("WM_LEAK_CHECK") }
        let fake = try FakeWm("/usr/bin/env > \"$DIR/env.txt\"\necho '{\"v\": 1, \"ok\": true}'")

        func environment(sshAuthSock: String?) async throws -> [String: String] {
            _ = await client(fake, sshAuthSock: sshAuthSock).run(.status)
            let lines = try #require(fake.text("env.txt")).split(separator: "\n")
            var values: [String: String] = [:]
            for line in lines {
                let parts = line.split(separator: "=", maxSplits: 1)
                values[String(parts[0])] = parts.count > 1 ? String(parts[1]) : ""
            }
            // Set by /bin/sh itself for every script it runs.
            for name in ["PWD", "OLDPWD", "SHLVL", "_"] { values[name] = nil }
            return values
        }

        let path = WmLocator.launchdPath(home: home)
        #expect(try await environment(sshAuthSock: "/private/tmp/agent.sock") == [
            "HOME": "/Users/owner", "USER": "owner", "LANG": "en_US.UTF-8", "PATH": path,
            "SSH_AUTH_SOCK": "/private/tmp/agent.sock",
        ])
        #expect(try await environment(sshAuthSock: nil) == [
            "HOME": "/Users/owner", "USER": "owner", "LANG": "en_US.UTF-8", "PATH": path,
        ])
    }

    @Test func stdinIsDevNull() async throws {
        let fake = try FakeWm("""
            if [ "$(stat -L -f %Hr,%Lr /dev/stdin)" = "$(stat -f %Hr,%Lr /dev/null)" ]; then
              echo '{"v": 1, "ok": true, "stdin": "null"}'
            else
              echo '{"v": 1, "ok": true, "stdin": "other"}'
            fi
            """)

        let outcome = await client(fake).run(.status)

        guard case .answer(let data, exit: 0) = outcome else {
            Issue.record("expected an answer, got \(outcome)")
            return
        }
        #expect(String(decoding: data, as: UTF8.self).contains(#""stdin": "null""#))
    }

    @Test func cancelSendsSigtermThenSigkillAfter5s() async throws {
        let fake = try FakeWm("""
            trap 'echo term >> "$DIR/signals"' TERM
            sleep 20 >/dev/null 2>&1 &
            echo $! > "$DIR/child"
            echo $$ > "$DIR/pid"
            while :; do sleep 0.1; done
            """)
        let wm = client(fake, killGrace: .milliseconds(500))
        let command = WmCommand.ctl(.restart)

        let run = Task { await wm.run(command) }
        #expect(await waitForFile(fake.folder.file("pid")))
        let cancelled = ContinuousClock.now
        await wm.cancel(joinKey: command.joinKey)
        let outcome = await outcome(of: run, killing: fake, after: .seconds(4))

        #expect(outcome == .cancelled)
        #expect(fake.text("signals")?.contains("term") == true)
        #expect(ContinuousClock.now - cancelled >= .milliseconds(500))
        #expect(ContinuousClock.now - cancelled < .seconds(3))
        #expect(!isRunning(fake.text("pid")))
        // The signals go to the process group: a script's own children stop with it.
        #expect(await eventuallyStopped(fake.text("child")))
        #expect(WmClient.killGrace == .seconds(5))
    }

    @Test func aJoinGetsFifteenSecondsToSendItsCancelAndOtherCommandsKeepTheirGrace() {
        let join = WmCommand.join(server: URL(string: "https://agents.murygin.app")!, name: "MacBook")

        #expect(WmClient.joinKillGrace == .seconds(15))
        #expect(WmClient.killGrace(for: join, normal: WmClient.killGrace) == .seconds(15))
        #expect(WmClient.killGrace(for: join, normal: .milliseconds(300)) == .seconds(15))
        #expect(WmClient.killGrace(for: .status, normal: WmClient.killGrace) == .seconds(5))
        #expect(WmClient.killGrace(for: .install(watchdog: true), normal: .milliseconds(300)) == .milliseconds(300))
        #expect(WmClient.killGrace(for: .toolsRun(tool: "uv", action: "update"), normal: .seconds(5)) == .seconds(5))
    }

    @Test func aStoppedJoinOutlivesTheNormalGraceToPrintItsLastLine() async throws {
        // Like tether during a slow create: the stop is held, then the cancel and the done line follow.
        let fake = try FakeWm("""
            trap 'sleep 1; echo "{\\"t\\": \\"done\\", \\"ok\\": false, \\"error\\": {\\"code\\": \\"cancelled\\", \\"message\\": \\"Stopped by you\\"}}"; exit 1' TERM
            echo $$ > "$DIR/pid"
            while :; do sleep 0.1; done
            """)
        let wm = client(fake, killGrace: .milliseconds(300))
        let join = WmCommand.join(server: URL(string: "https://agents.murygin.app")!, name: "MacBook")

        let collect = Task {
            var items: [WmStreamItem] = []
            for await item in wm.stream(join) { items.append(item) }
            return items
        }
        #expect(await waitForFile(fake.folder.file("pid")))
        await wm.cancel(joinKey: join.joinKey)
        let items = await collect.value

        let stopped = WmFailure(code: "cancelled", message: "Stopped by you")
        #expect(items.contains(.join(.done(ok: false, machineID: nil, name: nil, error: stopped))))
    }

    @Test func aMissingWmIsNotFound() async throws {
        let folder = TempFolder()
        let wm = WmClient(wm: folder.file("wm"), home: home, user: "owner", sshAuthSock: nil)

        #expect(await wm.run(.status) == .notFound)
        var items: [WmStreamItem] = []
        for await item in wm.stream(.install(watchdog: true)) {
            items.append(item)
        }
        #expect(items == [.end(.notFound)])
    }

    @Test func everyCommandHasItsArgvAndTimeout() {
        let table: [(WmCommand, [String], Duration)] = [
            (.status, ["status", "--json"], .seconds(10)),
            (.doctor, ["doctor", "--json"], .seconds(30)),
            (.configGet, ["config", "get", "--json"], .seconds(10)),
            (.configSet(key: "roots", json: #"["/a"]"#),
             ["config", "set", "roots", #"["/a"]"#, "--json"], .seconds(10)),
            (.ctl(.start), ["ctl", "start", "--json"], .seconds(60)),
            (.ctl(.stop), ["ctl", "stop", "--json"], .seconds(60)),
            (.ctl(.restart), ["ctl", "restart", "--json"], .seconds(60)),
            (.ctl(.update(tag: "v0.5.0")), ["ctl", "update", "v0.5.0", "--json"], .seconds(960)),
            (.tools, ["tools", "--json"], .seconds(30)),
            (.toolsRun(tool: "uv", action: "update"),
             ["tools", "run", "uv", "update", "--json"], .seconds(960)),
            (.prepareCswap, ["tools", "prepare", "cswap", "--json"], .seconds(150)),
            (.pair(code: "ABCD2345", server: "https://agents.murygin.app"),
             ["pair", "ABCD2345", "--server", "https://agents.murygin.app", "--json"], .seconds(30)),
            (.install(watchdog: true), ["install", "--watchdog"], .seconds(120)),
            (.install(watchdog: false), ["install"], .seconds(120)),
        ]
        for (command, argv, timeout) in table {
            #expect(command.argv == argv)
            #expect(command.timeout == timeout)
        }
        let streaming = table.map(\.0).filter(\.streams)
        #expect(streaming == [.toolsRun(tool: "uv", action: "update"), .install(watchdog: true),
                              .install(watchdog: false)])
        #expect(WmCommand.configSet(key: "roots", json: "[]").joinKey
            != WmCommand.configSet(key: "roots", json: #"["/a"]"#).joinKey)
    }

    @Test func everyCommandRunsTheWmFileItWasGiven() async throws {
        let fake = try FakeWm("echo '{}'")
        let wm = client(fake)

        _ = await wm.run(.status)
        _ = await wm.run(.doctor)
        _ = await wm.run(.ctl(.update(tag: "v0.6.0")))
        for await _ in wm.stream(.install(watchdog: true)) {}
        for await _ in wm.stream(.toolsRun(tool: "uv", action: "update")) {}

        #expect(fake.calls() == [
            "status|--json|", "doctor|--json|", "ctl|update|v0.6.0|--json|", "install|--watchdog|",
            "tools|run|uv|update|--json|",
        ])
    }
}
