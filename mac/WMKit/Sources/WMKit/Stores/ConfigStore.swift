import Foundation
import Observation

/// The agent's `config.toml`, read and written only through `wm config`.
@MainActor
@Observable
public final class ConfigStore {
    public private(set) var config: ConfigAnswer?
    public private(set) var loading = false
    /// The key being set.
    public private(set) var saving: String?
    public private(set) var lastSet: ConfigSetAnswer?
    /// The last failure, as wm worded it.
    public private(set) var problem: String?

    @ObservationIgnored private let status: StatusStore

    public init(status: StatusStore) {
        self.status = status
    }

    public func load() async {
        await load(fresh: false)
    }

    private func load(fresh: Bool) async {
        guard let client = status.wmClient() else {
            problem = WmOutcome.notFound.problem
            return
        }
        loading = true
        let reply = await client.run(.configGet, fresh: fresh).reply(ConfigAnswer.self)
        loading = false
        if case .ok(let answer) = reply {
            config = answer
            problem = nil
        } else {
            problem = reply.message
        }
    }

    /// Sets one key to `value` as JSON; then reads the config and `wm status` again.
    @discardableResult
    public func set(_ key: String, to value: some Encodable) async -> ConfigSetAnswer? {
        guard let client = status.wmClient() else {
            problem = WmOutcome.notFound.problem
            return nil
        }
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.withoutEscapingSlashes, .sortedKeys]
        guard let json = try? encoder.encode(value) else { return nil }
        saving = key
        let reply = await client.run(.configSet(key: key, json: String(decoding: json, as: UTF8.self)))
            .reply(ConfigSetAnswer.self)
        saving = nil
        guard case .ok(let answer) = reply else {
            problem = reply.message
            return nil
        }
        lastSet = answer
        problem = nil
        await load(fresh: true)
        await status.refreshAfterAction()
        return answer
    }
}
