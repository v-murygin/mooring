import Foundation
import Testing
import WMKit

@MainActor
struct ConfigStoreTests {
    private let state = TempFolder()

    private func stores(_ fake: FakeWm) -> (StatusStore, ConfigStore) {
        let client = WmClient(
            wm: fake.url, home: URL(fileURLWithPath: "/Users/owner", isDirectory: true),
            user: "owner", sshAuthSock: nil
        )
        let status = StatusStore(stateDir: state.url, client: client, isAlive: { _ in true })
        return (status, ConfigStore(status: status))
    }

    private func configWm(setAnswer: String, setExit: Int32 = 0) throws -> FakeWm {
        let fake = try FakeWm("""
            case "$1 $2" in
              "config set") cat "$DIR/set.json"; exit \(setExit) ;;
              "config get") cat "$DIR/get.json" ;;
              "status --json") cat "$DIR/status.json" ;;
              *) echo 'usage: wm <command>' >&2; exit 2 ;;
            esac
            """)
        try fake.answer(setAnswer, as: "set.json")
        try fake.answer(ContractFiles.text("wm-config-v1.json"), as: "get.json")
        try fake.answer(ContractFiles.text("wm-status-v1.json"), as: "status.json")
        return fake
    }

    @Test func setSendsOneKeyWithJson() async throws {
        let fake = try configWm(setAnswer: ContractFiles.text("wm-config-set-v1.json"))
        let (status, config) = stores(fake)

        let roots = ["/Users/owner/Development", "/Users/owner/Documents/code"]
        let answer = await config.set("roots", to: roots)
        _ = await config.set("keep_awake.when", to: "off")

        #expect(answer?.applies == .known(.restart))
        #expect(config.lastSet?.key == "roots")
        #expect(config.problem == nil)
        #expect(config.config?.config.rootsEffective == ["/Users/owner"])
        #expect(config.config?.config.codexHomes == ["/Users/owner/.codex"])
        #expect(status.wm != nil)
        let sets = fake.calls().filter { $0.hasPrefix("config|set|") }
        #expect(sets == [
            #"config|set|roots|["/Users/owner/Development","/Users/owner/Documents/code"]|--json|"#,
            #"config|set|keep_awake.when|"off"|--json|"#,
        ])
        #expect(fake.calls().prefix(3) == [sets[0], "config|get|--json|", "status|--json|"])
    }

    @Test func writesTheAgentsListsAndChecksACommand() async throws {
        let fake = try FakeWm("""
            case "$1 $2" in
              "config set") cat "$DIR/set.json" ;;
              "config get") cat "$DIR/get.json" ;;
              "status --json") cat "$DIR/status.json" ;;
              "agents check") cat "$DIR/check.json" ;;
              *) echo 'usage: wm <command>' >&2; exit 2 ;;
            esac
            """)
        try fake.answer(ContractFiles.text("wm-config-set-custom-agents-v1.json"), as: "set.json")
        try fake.answer(ContractFiles.text("wm-config-v1.json"), as: "get.json")
        try fake.answer(ContractFiles.text("wm-status-v1.json"), as: "status.json")
        try fake.answer(ContractFiles.text("wm-agents-check-v1.json"), as: "check.json")
        let (_, config) = stores(fake)

        _ = await config.setDisabledAgents(["hermes", "agy"])
        let answer = await config.setCustomAgents([
            CustomAgent(name: "goose", label: nil, command: "goose", args: ["acp"], env: ["K": "v"]),
        ])
        let check = await config.checkAgent(command: ["goose", "acp"], env: ["K": "v"])

        #expect(answer?.applies == .known(.restart))
        #expect(try check.get().works)
        let sets = fake.calls().filter { $0.hasPrefix("config|set|") }
        #expect(sets == [
            #"config|set|disabled_agents|["hermes","agy"]|--json|"#,
            #"config|set|custom_agents|[{"args":["acp"],"command":"goose","env":{"K":"v"},"name":"goose"}]|--json|"#,
        ])
        #expect(fake.calls().contains("agents|check|--env|K=v|--json|--|goose|acp|"))
    }

    @Test func writesCodexHomes() async throws {
        let fake = try configWm(setAnswer: ContractFiles.text("wm-config-set-v1.json"))
        let (_, config) = stores(fake)

        let answer = await config.setCodexHomes(["/Users/owner/.codex", "/Users/owner/codex-work"])

        #expect(answer != nil)
        #expect(config.problem == nil)
        #expect(fake.calls().filter { $0.hasPrefix("config|set|") } == [
            #"config|set|codex_homes|["/Users/owner/.codex","/Users/owner/codex-work"]|--json|"#,
        ])
    }

    @Test func aSetHoldsTheControlsUntilTheConfigIsReadBack() async throws {
        let fake = try FakeWm("""
            case "$1 $2" in
              "config set") cat "$DIR/set.json" ;;
              "config get") sleep 1; cat "$DIR/get.json" ;;
              "status --json") cat "$DIR/status.json" ;;
            esac
            """)
        try fake.answer(ContractFiles.text("wm-config-set-v1.json"), as: "set.json")
        try fake.answer(ContractFiles.text("wm-config-v1.json"), as: "get.json")
        try fake.answer(ContractFiles.text("wm-status-v1.json"), as: "status.json")
        let (_, config) = stores(fake)

        let set = Task { await config.set("keep_awake.when", to: "off") }
        #expect(await eventually { fake.calls().contains("config|get|--json|") })
        #expect(config.saving == "keep_awake.when")
        _ = await set.value
        #expect(config.saving == nil)
        #expect(config.config != nil)
    }

    @Test func aBadValueFailureIsShownVerbatim() async throws {
        let failure = #"""
            {"v": 1, "ok": false,
             "error": {"code": "bad_value", "message": "roots: Desktop is not an absolute path"}}
            """#
        let fake = try configWm(setAnswer: failure, setExit: 1)
        let (_, config) = stores(fake)

        let answer = await config.set("roots", to: ["Desktop"])

        #expect(answer == nil)
        #expect(config.problem == "roots: Desktop is not an absolute path")
        #expect(config.saving == nil)
        #expect(fake.calls() == [#"config|set|roots|["Desktop"]|--json|"#])
    }

    @Test func loadReadsTheConfig() async throws {
        let fake = try configWm(setAnswer: "{}")
        let (_, config) = stores(fake)

        await config.load()

        #expect(config.config?.exists == false)
        let defaults = KeepAwakeSettings(
            when: .sessions, power: .ac, display: .allow, lid: .off, batteryFloor: .twenty
        )
        #expect(config.config?.config.keepAwake == defaults)
    }

    /// The modes a Mac forbids are Mooring's mode names, not Claude's flag values.
    @Test func forbiddenModesAreMooringModeNames() async throws {
        let fake = try configWm(setAnswer: "{}")
        let (_, config) = stores(fake)

        await config.load()

        #expect(config.config?.config.forbiddenModes == ["full"])
    }

    /// The models come from the agent's heartbeat, not from the config; the API key switch does.
    @Test func theConfigHasTheApiKeySwitchAndNoModels() async throws {
        let fake = try configWm(setAnswer: "{}")
        let (_, config) = stores(fake)

        await config.load()

        #expect(config.config?.config.claudeApiKey == false)
        let values = try ContractFiles.object("wm-config-v1.json")["config"] as? [String: Any]
        #expect(values?["models"] == nil)
    }
}
