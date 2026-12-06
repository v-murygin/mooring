import Foundation
import Testing
import WMKit

struct StatusDecodingTests {
    private func decode<T: Decodable>(_ type: T.Type, _ data: Data) throws -> T {
        try ContractDecoder.make().decode(T.self, from: data)
    }

    @Test func everyContractFixtureDecodes() throws {
        var decoded: Set<String> = []
        func fixture<T: Decodable>(_ type: T.Type, _ name: String) throws -> T {
            decoded.insert(name)
            return try decode(T.self, ContractFiles.data(name))
        }

        let agent = try fixture(AgentStatus.self, "status-v1.json")
        #expect(agent.v == 1)
        #expect(agent.writtenAt == utc("2026-11-22T05:01:12Z"))
        #expect(agent.agentVersion == "0.5.0")
        #expect(agent.machineName == "MacBook")
        #expect(agent.core.lastOkAt == utc("2026-11-22T05:01:05Z"))
        #expect(agent.core.failingSince == nil)
        #expect(agent.panel.open)
        #expect(agent.sessions.map(\.id) == [42, 41])
        #expect(agent.sessions[0].waiting && !agent.sessions[1].alive)
        #expect(agent.sessionsLive == 1 && agent.sessionsWaiting == 1)
        let account = try #require(agent.cswap?.accounts.first)
        #expect(account.alias == "work")
        #expect(account.usage?.fiveHour?.pct == 40)
        #expect(account.usage?.sevenDay?.resetsAt == utc("2026-11-25T00:00:00Z"))
        #expect(account.loginExpiresAt == utc("2026-12-20T00:00:00Z"))
        #expect(agent.keepAwake?.when == .known(.sessions))
        #expect(agent.keepAwake?.power == .known(.ac))
        #expect(agent.keepAwake?.display == .known(.allow))
        #expect(agent.keepAwake?.reason == "1 live session, on power")

        let watchdog = try fixture(WatchdogStatus.self, "watchdog-v1.json")
        #expect(watchdog.agent.running == true && !watchdog.agent.crashloop)
        #expect(watchdog.agent.aliveAgeSeconds == 3)
        #expect(watchdog.lastAction?.actor == "owner")

        let wm = try fixture(WmStatus.self, "wm-status-v1.json")
        #expect(wm.wmVersion == "0.5.0")
        #expect(wm.jobs.agent.pid == 4321 && wm.jobs.watchdog.pid == 811)
        #expect(wm.jobs.agent.plistCurrent == true)
        #expect(!wm.fuse.tripped)
        #expect(wm.agent == agent)
        #expect(wm.watchdog == watchdog)
        #expect(wm.power?.displaySleepMinutes?.battery == 2)
        #expect(wm.power?.holders?.first?.name == "PixelDancer")
        #expect(wm.power?.sleepDisabled == false)
        #expect(wm.busy == nil)

        let noPlist = try fixture(WmStatus.self, "wm-status-noplist-v1.json")
        #expect(!noPlist.jobs.watchdog.plist && noPlist.jobs.watchdog.plistCurrent == nil)

        let unknown = try fixture(WmStatus.self, "wm-status-unknown-v1.json")
        for job in [unknown.jobs.agent, unknown.jobs.watchdog] {
            #expect(job.loaded == nil && job.running == nil && job.pid == nil && job.enabled == nil)
            #expect(job.plist && job.plistCurrent == true)
        }
        #expect(unknown.agent == agent && unknown.watchdog == watchdog)

        let doctor = try fixture(DoctorReport.self, "wm-doctor-v1.json")
        #expect(!doctor.ok)
        #expect(doctor.checks.first?.fix == .action(id: "repair", label: "Repair Install"))
        #expect(doctor.checks.first { $0.id == "paired" }?.fix == nil)
        #expect(doctor.checks.first { $0.id == "roots_protected" }?.severity == .known(.info))

        let ctl = try fixture(CtlAnswer.self, "wm-ctl-v1.json")
        #expect(ctl.action == "restart")

        let config = try fixture(ConfigAnswer.self, "wm-config-v1.json")
        #expect(config.config.roots.isEmpty)
        #expect(config.config.rootsEffective == ["/Users/owner"])
        #expect(config.config.keepAwake.when == .known(.sessions))
        #expect(config.config.disabledAgents == ["hermes"])
        #expect(config.config.customAgents == [CustomAgent(
            name: "goose", label: "Goose", command: "/opt/homebrew/bin/goose", args: ["acp"],
            env: ["GOOSE_PROVIDER": "anthropic"])])
        #expect(config.config.skippedAgents == [SkippedAgent(name: "#2", reason: "command is required")])

        let custom = try fixture(ConfigSetAnswer.self, "wm-config-set-custom-agents-v1.json")
        #expect(custom.value == .list(["goose"]) && custom.applies == .known(.restart))

        let check = try fixture(AgentsCheckAnswer.self, "wm-agents-check-v1.json")
        #expect(check.works && check.signedIn == true && check.models == ["Agent's default"])

        let set = try fixture(ConfigSetAnswer.self, "wm-config-set-v1.json")
        #expect(set.key == "roots")
        #expect(set.value == .list(["/Users/owner/Development", "/Users/owner/Documents/code"]))
        #expect(set.applies == .known(.restart))
        #expect(set.warnings.count == 1)

        let homes = try fixture(ConfigSetAnswer.self, "wm-config-set-codex-homes-v1.json")
        #expect(homes.key == "codex_homes")
        #expect(homes.value == .list(["/Users/owner/.codex", "/Users/owner/.codex-work"]))
        #expect(homes.applies == .known(.restart))
        #expect(homes.warnings.isEmpty)

        let tools = try fixture(ToolsReport.self, "wm-tools-v1.json")
        #expect(tools.tools.map(\.id) == [
            "claude", "codex", "hermes", "agy", "opencode", "cswap", "tmux", "uv", "git", "gh", "brew",
        ])
        #expect(tools.tools.map(\.group) == [
            "agent", "agent", "agent", "agent", "agent", "accounts", "system", "helper", "system", "helper", "helper",
        ])
        #expect(tools.busy?.action == "tools run")
        let kinds = Set(tools.tools.flatMap(\.actions).map(\.kind))
        #expect(kinds == [.known(.run), .known(.check), .known(.copy)])
        let ghInstall = try #require(tools.tools.first { $0.id == "gh" }?.actions.first)
        #expect(!ghInstall.runnable && ghInstall.unavailable == "needs Homebrew")

        let prepared = try fixture(PreparedCswap.self, "wm-tools-prepare-v1.json")
        #expect(prepared.accounts == 2)

        let pair = try fixture(PairAnswer.self, "wm-pair-v1.json")
        #expect(pair.machineId == 5 && pair.replacedMachineId == 3)

        decoded.insert("wm-failure-v1.json")
        let failure = WmOutcome.answer(try ContractFiles.data("wm-failure-v1.json"), exit: 4)
        #expect(failure.reply(CtlAnswer.self) == .failed(WmFailure(
            code: "busy", message: "Another tether action is running: restart since 05:01"
        )))

        decoded.insert("wm-tools-run-v1.jsonl")
        #expect(try ContractFiles.lines("wm-tools-run-v1.jsonl").count == 4)

        // The app shows every message verbatim, so it holds no model of the catalog.
        decoded.insert("wm-errors-v1.json")
        let catalog = try ContractFiles.object("wm-errors-v1.json")
        #expect(catalog["v"] as? Int == 1)
        #expect((catalog["codes"] as? [String: String])?["busy"] != nil)

        #expect(decoded.union(Self.addedFixtures) == Set(try ContractFiles.names()))
    }

    /// The fixtures of the commands and keys added after agent 0.5.0, decoded by `everyNewFixtureDecodes`.
    static let addedFixtures: Set<String> = [
        "wm-status-0.5-v1.json", "wm-tools-0.5-v1.json", "wm-tools-latest-v1.json",
        "wm-accounts-switch-v1.json", "wm-machine-rename-v1.json", "wm-join-v1.jsonl",
        "wm-join-denied-v1.jsonl", "gh-release-view.json",
    ]

    @Test func everyNewFixtureDecodes() throws {
        let wm = try decode(WmStatus.self, ContractFiles.data("wm-status-v1.json"))
        #expect(wm.commands == ["accounts signin", "accounts switch", "agents check", "continue", "install --launcher", "join", "machine rename", "tools latest"])
        #expect(wm.jobs.agent.program == .known(.launcher))
        #expect(wm.jobs.agent.launcher == "/Applications/Tether.app/Contents/MacOS/agent-launcher")
        #expect(wm.jobs.agent.launcherOK == true)
        #expect(wm.launcherOff == false)
        #expect(wm.agent?.launcherPID == nil)
        var off = try ContractFiles.object("wm-status-v1.json")
        off["launcher_off"] = true
        #expect(try decode(WmStatus.self, ContractFiles.json(off)).launcherOff == true)
        let noPlist = try decode(WmStatus.self, ContractFiles.data("wm-status-noplist-v1.json"))
        #expect(noPlist.jobs.watchdog.program == nil && noPlist.jobs.watchdog.launcher == nil)
        #expect(noPlist.jobs.agent.program == .known(.launcher))

        let tools = try decode(ToolsReport.self, ContractFiles.data("wm-tools-v1.json"))
        #expect(tools.latestCheckedAt == utc("2026-11-22T05:00:00Z"))
        let rows = Dictionary(uniqueKeysWithValues: tools.tools.map { ($0.id, $0) })
        #expect(rows["claude"]?.update == .current)
        #expect(rows["claude"]?.latest == ToolLatest(version: "2.1.330", checkedAt: utc("2026-11-22T05:00:00Z"), error: nil))
        #expect(rows["cswap"]?.update == .available && rows["cswap"]?.latest?.version == "1.2.0")
        #expect(rows["uv"]?.update == .unknown && rows["uv"]?.latest?.version == nil)
        #expect(rows["uv"]?.latest?.error == WmFailure(code: "latest_failed", message: "Could not check uv: unexpected answer"))
        #expect(rows["git"]?.update == nil && rows["git"]?.latest == nil)

        let latest = try decode(ToolsReport.self, ContractFiles.data("wm-tools-latest-v1.json"))
        let gh = try #require(latest.tools.first { $0.id == "gh" })
        #expect(gh.update == .available && gh.latest?.version == "2.105.0")
        #expect(gh.actions.map(\.id) == ["update", "signin"])
        #expect(gh.actions.first?.display == "brew upgrade gh" && gh.actions.first?.runnable == true)
        #expect(latest.latestCheckedAt == utc("2026-11-22T05:12:00Z"))

        let switched = try decode(AccountsSwitchAnswer.self, ContractFiles.data("wm-accounts-switch-v1.json"))
        #expect(switched == AccountsSwitchAnswer(account: 2, changed: true))

        let renamed = try decode(MachineRenameAnswer.self, ContractFiles.data("wm-machine-rename-v1.json"))
        #expect(renamed == MachineRenameAnswer(machineId: 3, name: "MacBook"))

        #expect(try ContractFiles.lines("wm-join-v1.jsonl").map { try decode(JoinEvent.self, $0) }.count == 4)
        #expect(try ContractFiles.lines("wm-join-denied-v1.jsonl").map { try decode(JoinEvent.self, $0) }.count == 2)

        let release = try JSONDecoder().decode(GhRelease.self, from: ContractFiles.data("gh-release-view.json"))
        #expect(release == GhRelease(tagName: "v0.6.1", isDraft: false, isPrerelease: false, assets: [
            GhAsset(name: "Tether-0.6.1.dmg", size: 9_123_456), GhAsset(name: "Tether-0.6.1.dmg.sha256", size: 83),
        ]))

        let old = try decode(WmStatus.self, ContractFiles.data("wm-status-0.5-v1.json"))
        let oldTools = try decode(ToolsReport.self, ContractFiles.data("wm-tools-0.5-v1.json"))
        #expect(old.wmVersion == "0.5.0" && oldTools.tools.count == 7)
    }

    @Test func theFrozenOldAgentFixturesDecodeWithTheNewModels() throws {
        let old = try decode(WmStatus.self, ContractFiles.data("wm-status-0.5-v1.json"))
        let new = try decode(WmStatus.self, ContractFiles.data("wm-status-v1.json"))
        #expect(old.commands == [] && old.launcherOff == false)
        for job in [old.jobs.agent, old.jobs.watchdog] {
            #expect(job.program == nil && job.launcher == nil && job.launcherOK == nil)
        }
        #expect(old.jobs.agent.pid == new.jobs.agent.pid && old.jobs.agent.plistCurrent == true)
        // Its status part has cswap's accounts where per-agent accounts go now: the app reads none.
        #expect(old.agent == nil)

        let tools = try decode(ToolsReport.self, ContractFiles.data("wm-tools-0.5-v1.json"))
        #expect(tools.latestCheckedAt == nil)
        for row in tools.tools {
            #expect(row.update == nil && row.latest == nil, "\(row.id)")
        }
        #expect(tools.tools.map(\.id) == ["claude", "cswap", "tmux", "uv", "git", "gh", "brew"])
    }

    @Test func joinStreamsDecodeInOrder() throws {
        let approved = try ContractFiles.lines("wm-join-v1.jsonl").map { try decode(JoinEvent.self, $0) }
        let request = JoinEvent.request(
            id: "6f2c4e1a-8b3d-4f5e-9a7c-1d2e3f4a5b6c", fingerprint: "BRW6-K5HH",
            expiresAt: utc("2026-11-22T10:52:00Z"), server: "https://agents.murygin.app"
        )
        #expect(approved == [
            request, .waiting(reachable: false), .waiting(reachable: true),
            .done(ok: true, machineID: 3, name: "MacBook", error: nil),
        ])

        let denied = try ContractFiles.lines("wm-join-denied-v1.jsonl").map { try decode(JoinEvent.self, $0) }
        #expect(denied == [
            request,
            .done(ok: false, machineID: nil, name: nil,
                  error: WmFailure(code: "join_denied", message: "The request was denied in the panel")),
        ])
        #expect(throws: DecodingError.self) {
            try decode(JoinEvent.self, Data(#"{"t": "later"}"#.utf8))
        }
    }

    @Test func anUnknownUpdateVerdictReadsAsUnknown() throws {
        let tools = try ContractFiles.decode(ToolsReport.self, "wm-tools-v1.json") { object in
            var rows = object["tools"] as! [[String: Any]]
            rows[0]["update"] = "someday"
            rows[1]["latest"] = ["version": NSNull(), "checked_at": NSNull(), "error": NSNull()]
            object["tools"] = rows
        }
        #expect(tools.tools[0].update == .unknown)
        #expect(tools.tools[1].latest == ToolLatest(version: nil, checkedAt: nil, error: nil))
    }

    @Test func decodesHandoffs() throws {
        let agent = try decode(AgentStatus.self, ContractFiles.data("status-v1.json"))
        #expect(agent.handoffs.map(\.sessionId) == [40])
        #expect(agent.handoffs.first?.at == utc("2026-11-22T04:30:00Z"))
        let wm = try decode(WmStatus.self, ContractFiles.data("wm-status-v1.json"))
        #expect(wm.commands.contains("continue"))
        let without = try ContractFiles.decode(AgentStatus.self, "status-v1.json") { $0["handoffs"] = nil }
        #expect(without.handoffs == [])
    }

    @Test func aLauncherPidDecodes() throws {
        let agent = try ContractFiles.decode(AgentStatus.self, "status-v1.json") { $0["launcher_pid"] = 4320 }
        #expect(agent.launcherPID == 4320 && agent.pid == 4321)
    }

    @Test func anUnknownProgramKeepsTheJob() throws {
        let wm = try ContractFiles.decode(WmStatus.self, "wm-status-v1.json") { object in
            var jobs = object["jobs"] as! [String: Any]
            var agent = jobs["agent"] as! [String: Any]
            agent["program"] = "something-later"
            jobs["agent"] = agent
            object["jobs"] = jobs
        }
        #expect(wm.jobs.agent.program == .unknown("something-later"))
        #expect(wm.jobs.agent.pid == 4321)
    }

    @Test func unknownExtraKeysAreIgnored() throws {
        var object = try ContractFiles.object("status-v1.json")
        object["a_key_from_later"] = ["nested": [1, 2]]
        var core = object["core"] as! [String: Any]
        core["another"] = "value"
        object["core"] = core

        let plain = try decode(AgentStatus.self, ContractFiles.data("status-v1.json"))
        let extended = try decode(AgentStatus.self, ContractFiles.json(object))

        #expect(extended == plain)
    }

    @Test func decodesAgentsAndAccounts() throws {
        let agent = try decode(AgentStatus.self, ContractFiles.data("status-v1.json"))

        #expect(agent.agents.map(\.agent) == ["claude", "codex", "hermes"])
        #expect(agent.agents[0].version == "2.1.337" && agent.agents[0].signedIn && agent.agents[0].models == 3)
        #expect(agent.agents[2].minVersion == "0.23.4" && !agent.agents[2].belowMin)
        #expect(agent.agents[0].minVersion == nil)
        #expect(agent.accounts.map(\.agent) == ["claude", "codex"])
        let codex = agent.accounts[1]
        #expect(codex.id == 1 && codex.label == "b@example.com" && codex.active && codex.signedIn)
        #expect(codex.usage?.fiveHour == UsageWindow(pct: 12, resetsAt: utc("2026-11-22T06:00:00Z")))
        #expect(codex.usage?.sevenDay == nil)
        #expect(agent.cswap?.active == 2 && agent.cswap?.autoRunning == false)
        #expect(agent.cswapVersion == "0.29.0")
    }

    @Test func anUnreadableAccountUsageIsNilAndTheStatusStillDecodes() throws {
        let agent = try ContractFiles.decode(AgentStatus.self, "status-v1.json") { object in
            var accounts = object["accounts"] as? [[String: Any]] ?? []
            accounts[0]["usage"] = ["five_hour": ["pct": 40, "resets_at": "2026-11-25T00:00Z"]]
            object["accounts"] = accounts
        }

        #expect(agent.accounts.count == 2)
        #expect(agent.accounts[0].usage == nil)
        #expect(agent.accounts[0].agent == "claude")
        #expect(agent.accounts[1].usage?.fiveHour?.pct == 12)
    }

    @Test func noCswapIsNilAndNoAccountsIsEmpty() throws {
        let agent = try ContractFiles.decode(AgentStatus.self, "status-v1.json") { object in
            object["cswap"] = NSNull()
            object["accounts"] = []
            object["agents"] = []
        }

        #expect(agent.cswap == nil && agent.accounts.isEmpty && agent.agents.isEmpty)
    }

    @Test func aMissingOptionalIsNil() throws {
        var object = try ContractFiles.object("status-v1.json")
        object["machine_name"] = nil
        object["keep_awake"] = nil
        object["cswap_version"] = NSNull()

        let agent = try decode(AgentStatus.self, ContractFiles.json(object))

        #expect(agent.machineName == nil)
        #expect(agent.keepAwake == nil)
        #expect(agent.cswapVersion == nil)
        #expect(agent.sessionsLive == 1)
    }

    @Test func aNullUsageWindowKeepsTheRestOfTheFile() throws {
        var object = try ContractFiles.object("status-v1.json")
        var accounts = object["cswap"] as! [String: Any]
        var rows = accounts["accounts"] as! [[String: Any]]
        rows[0]["usage"] = ["fiveHour": NSNull(), "sevenDay": ["pct": NSNull(), "resetsAt": NSNull()]]
        rows.append(["number": NSNull(), "email": NSNull(), "alias": NSNull(), "active": true,
                     "usage": NSNull(), "login_expires_at": NSNull()])
        accounts["accounts"] = rows
        object["cswap"] = accounts

        let agent = try decode(AgentStatus.self, ContractFiles.json(object))
        let decoded = try #require(agent.cswap?.accounts)

        #expect(decoded[0].usage?.fiveHour == nil)
        #expect(decoded[0].usage?.sevenDay == UsageWindow(pct: nil, resetsAt: nil))
        #expect(decoded[1].usage == nil && decoded[1].active)
        #expect(agent.machineName == "MacBook")
    }

    @Test func aV2FileReportsANewerAgent() throws {
        let newer = Data(#"{"v": 2, "everything": "renamed"}"#.utf8)
        let current = try ContractFiles.data("status-v1.json")

        #expect(ContractDecoder.read(AgentStatus.self, from: newer) == .newer(version: 2))
        #expect(ContractDecoder.read(WatchdogStatus.self, from: newer) == .newer(version: 2))
        #expect(WmOutcome.answer(newer, exit: 0).reply(WmStatus.self) == .newerContract(2))
        guard case .value(let agent) = ContractDecoder.read(AgentStatus.self, from: current) else {
            Issue.record("status-v1.json did not read as a value")
            return
        }
        #expect(agent.pid == 4321)
        #expect(ContractVersion.supported == 1)
        #expect(ContractVersion.minAgent == SemVer(0, 5, 0))
    }

    @Test func aFileThatIsNotTheContractIsUnreadable() {
        let reading = ContractDecoder.read(AgentStatus.self, from: Data(#"{"v": 1, "pid": "x"}"#.utf8))
        guard case .unreadable = reading else {
            Issue.record("expected unreadable, got \(reading)")
            return
        }
    }

    @Test func toolRunLinesDecodeInOrder() throws {
        let events = try ContractFiles.lines("wm-tools-run-v1.jsonl").map {
            try decode(ToolRunEvent.self, $0)
        }

        #expect(events.count == 4)
        #expect(events[0] == .start(
            tool: "claude", action: "install",
            display: "curl -fsSL https://claude.ai/install.sh | bash",
            at: utc("2026-11-22T05:10:00Z")
        ))
        #expect(events[1] == .line("Setting up Claude Code..."))
        #expect(events[2] == .line("Downloading Claude Code..."))
        guard case .done(let done) = events[3] else {
            Issue.record("the last line is not done")
            return
        }
        #expect(!done.ok)
        #expect(done.exit == -15)
        #expect(done.seconds == 12.4)
        #expect(done.error == WmFailure(code: "cancelled", message: "Stopped by you"))
        #expect(done.tool?.id == "claude" && done.tool?.found == false)
        #expect(done.tool?.actions.first?.downloads == "https://claude.ai/install.sh")
    }

    @Test func aJobWithoutAPlistDecodes() throws {
        var object = try ContractFiles.object("wm-status-v1.json")
        var jobs = object["jobs"] as! [String: Any]
        jobs["watchdog"] = [
            "label": "com.murygin.workflow-murygin.watchdog", "plist": false, "plist_current": NSNull(),
            "loaded": false, "running": false, "pid": NSNull(), "enabled": true,
        ]
        object["jobs"] = jobs

        let reply = WmOutcome.answer(try ContractFiles.json(object), exit: 0).reply(WmStatus.self)

        guard case .ok(let status) = reply else {
            Issue.record("expected a status, got \(reply)")
            return
        }
        #expect(status.jobs.watchdog.plistCurrent == nil)
        #expect(!status.jobs.watchdog.plist && status.jobs.watchdog.pid == nil)
        #expect(status.jobs.agent.plistCurrent == true)
    }

    @Test func aWatchdogProbeLaunchdDidNotAnswerKeepsTheFile() throws {
        var object = try ContractFiles.object("watchdog-v1.json")
        var probe = object["agent"] as! [String: Any]
        for key in ["loaded", "running", "pid", "enabled"] { probe[key] = NSNull() }
        object["agent"] = probe

        let watchdog = try decode(WatchdogStatus.self, ContractFiles.json(object))

        #expect(watchdog.agent.loaded == nil && watchdog.agent.running == nil)
        #expect(watchdog.agent.pid == nil && watchdog.agent.enabled == nil)
        #expect(watchdog.agent.aliveAgeSeconds == 3 && watchdog.restartsLastHour == 0)
    }

    @Test func anUnknownKeepAwakeValueKeepsTheStatusFile() throws {
        var object = try ContractFiles.object("status-v1.json")
        var keepAwake = object["keep_awake"] as! [String: Any]
        keepAwake["when"] = "night"
        keepAwake["power"] = "solar"
        keepAwake["display"] = "dim"
        object["keep_awake"] = keepAwake

        let agent = try decode(AgentStatus.self, ContractFiles.json(object))

        #expect(agent.keepAwake?.when == .unknown("night"))
        #expect(agent.keepAwake?.when.value == nil && agent.keepAwake?.when.text == "night")
        #expect(agent.keepAwake?.power == .unknown("solar"))
        #expect(agent.keepAwake?.display == .unknown("dim"))
        #expect(agent.keepAwake?.active == true)
        #expect(agent.sessionsLive == 1)
    }

    @Test func unknownConfigValuesKeepTheAnswers() throws {
        var config = try ContractFiles.object("wm-config-v1.json")
        var values = config["config"] as! [String: Any]
        values["keep_awake"] = ["when": "night", "power": "ac", "display": "allow"]
        config["config"] = values
        var set = try ContractFiles.object("wm-config-set-v1.json")
        set["applies"] = "reboot"
        set["value"] = true

        let answer = try decode(ConfigAnswer.self, ContractFiles.json(config))
        let setAnswer = try decode(ConfigSetAnswer.self, ContractFiles.json(set))

        #expect(answer.config.keepAwake.when == .unknown("night"))
        #expect(answer.config.keepAwake.power == .known(.ac))
        #expect(setAnswer.applies == .unknown("reboot"))
        #expect(setAnswer.value == .other)
        #expect(setAnswer.warnings.count == 1)
    }

    @Test func anUnknownSeverityReadsAsInfoAndAnUnknownFixShowsNoButton() throws {
        var doctor = try ContractFiles.object("wm-doctor-v1.json")
        var checks = doctor["checks"] as! [[String: Any]]
        checks[0]["severity"] = "notice"
        let running = try #require(checks.firstIndex { $0["id"] as? String == "agent_running" })
        checks[running]["fix"] = ["kind": "link", "action": NSNull(), "label": "Open", "text": NSNull()]
        doctor["checks"] = checks

        let report = try decode(DoctorReport.self, ContractFiles.json(doctor))

        #expect(report.checks.count == checks.count)
        #expect(report.checks[0].severity == .unknown("notice"))
        #expect(report.checks[0].level == .info)
        #expect(report.checks[running].fix == nil)
        #expect(report.checks[running].level == .error)
    }

    @Test func anUnknownActionKindKeepsTheToolsReportAndTheDoneLine() throws {
        var tools = try ContractFiles.object("wm-tools-v1.json")
        var rows = tools["tools"] as! [[String: Any]]
        var actions = rows[0]["actions"] as! [[String: Any]]
        actions[0]["kind"] = "link"
        rows[0]["actions"] = actions
        tools["tools"] = rows
        var done = try JSONSerialization.jsonObject(
            with: try #require(ContractFiles.lines("wm-tools-run-v1.jsonl").last)
        ) as! [String: Any]
        done["tool"] = rows[0]

        let report = try decode(ToolsReport.self, ContractFiles.json(tools))
        let event = try decode(ToolRunEvent.self, ContractFiles.json(done))

        #expect(report.tools[0].actions[0].kind == .unknown("link"))
        #expect(report.tools[0].actions[1].kind == .known(.copy))
        #expect(report.tools.count == 11)
        guard case .done(let line) = event else {
            Issue.record("expected the done line, got \(event)")
            return
        }
        #expect(line.tool?.actions.first?.kind == .unknown("link"))
    }
}
