import Foundation
import Observation

/// The agent's `config.toml`, read and written only through `wm config`.
@MainActor
@Observable
public final class ConfigStore {
    private var lastConfig: ConfigAnswer?
    private var lastProblem: String?

    /// The config last read, while the agent still takes `wm config`: one that turned older or
    /// newer than the app offers no values from before.
    public var config: ConfigAnswer? { refusal == nil ? lastConfig : nil }

    /// The agent's version when it takes no `wm config`, else the last failure as wm worded it.
    public var problem: String? { refusal ?? lastProblem }

    private var refusal: String? { VersionCheck.refusal(.configGet, availability: status.availability) }

    public private(set) var loading = false
    /// The key being set.
    public private(set) var saving: String?
    public private(set) var lastSet: ConfigSetAnswer?

    @ObservationIgnored private let status: StatusStore

    public init(status: StatusStore) {
        self.status = status
    }

    public func load() async {
        await load(fresh: false)
    }

    private func load(fresh: Bool) async {
        guard refusal == nil else {
            lastConfig = nil
            return
        }
        guard let client = status.wmClient() else {
            lastProblem = WmOutcome.notFound.problem
            return
        }
        loading = true
        let reply = await client.run(.configGet, fresh: fresh).reply(ConfigAnswer.self)
        loading = false
        if case .ok(let answer) = reply {
            lastConfig = answer
            lastProblem = nil
        } else {
            lastProblem = reply.message
        }
    }

    /// Writes Codex's account folders, the first one the default; `CodexHomesEdit` builds the list.
    @discardableResult
    public func setCodexHomes(_ homes: [String]) async -> ConfigSetAnswer? {
        await set("codex_homes", to: homes)
    }

    /// Turns the agents in `disabled` off on this Mac, every other on; the agent reads it live.
    @discardableResult
    public func setDisabledAgents(_ disabled: [String]) async -> ConfigSetAnswer? {
        await set("disabled_agents", to: disabled)
    }

    /// Writes the owner's ACP agents; the agent uses them after it restarts.
    @discardableResult
    public func setCustomAgents(_ agents: [CustomAgent]) async -> ConfigSetAnswer? {
        await set("custom_agents", to: agents)
    }

    /// Runs `wm agents check` on a command the owner is adding: its answer, or why wm could not
    /// run it or refused it. Leaves `problem`, the config's own, alone.
    public func checkAgent(command: [String], env: [String: String]) async -> Result<AgentsCheckAnswer, CheckFailure> {
        guard let client = status.wmClient() else { return .failure(CheckFailure(WmOutcome.notFound.problem)) }
        let reply = await client.run(.agentsCheck(command: command, env: env)).reply(AgentsCheckAnswer.self)
        guard case .ok(let answer) = reply else { return .failure(CheckFailure(reply.message)) }
        return .success(answer)
    }

    public struct CheckFailure: Error, Equatable {
        public let message: String
        init(_ message: String?) { self.message = message ?? "The check did not answer" }
    }

    /// Sets one key to `value` as JSON; then reads the config and `wm status` again. `saving`
    /// holds until the config read back shows the new value, so no control offers the old one.
    @discardableResult
    public func set(_ key: String, to value: some Encodable) async -> ConfigSetAnswer? {
        guard refusal == nil else {
            lastConfig = nil
            return nil
        }
        guard let client = status.wmClient() else {
            lastProblem = WmOutcome.notFound.problem
            return nil
        }
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.withoutEscapingSlashes, .sortedKeys]
        guard let json = try? encoder.encode(value) else { return nil }
        saving = key
        let reply = await client.run(.configSet(key: key, json: String(decoding: json, as: UTF8.self)))
            .reply(ConfigSetAnswer.self)
        guard case .ok(let answer) = reply else {
            saving = nil
            lastProblem = reply.message
            return nil
        }
        lastSet = answer
        lastProblem = nil
        await load(fresh: true)
        saving = nil
        await status.refreshAfterAction()
        return answer
    }
}
