import Foundation
import Observation

/// The Rename sheet's value and its one action, `mooring machine rename`. The name core answers
/// shows at once; the agent's own reading takes over once it has moved on.
@MainActor
@Observable
public final class RenameFlow {
    /// A new name makes the last failure stale.
    public var text = "" {
        didSet { if text != oldValue { failure = nil } }
    }
    /// The name the sheet opened with.
    public private(set) var current: String?
    /// core's or mooring's reason the last Rename failed, shown under the field.
    public private(set) var failure: String?
    public private(set) var renaming = false
    private var renamed: (before: String?, name: String)?

    @ObservationIgnored private let status: StatusStore

    public init(status: StatusStore) {
        self.status = status
    }

    /// Fills the field with the name shown now.
    public func begin(current: String?) {
        self.current = current
        text = current ?? ""
        failure = nil
    }

    public var check: NameCheck { NameRule.check(text, current: current) }

    /// Why Rename is off although the name may be fine.
    public var blocker: String? {
        if let refusal = VersionCheck.refusal(.machineRename(name: ""), availability: status.availability) {
            return refusal
        }
        return status.pairRunning ? BusyReason.pairing : nil
    }

    public var canRename: Bool {
        guard case .ok = check else { return false }
        return !renaming && blocker == nil
    }

    /// Renames this Mac; true when core took the name.
    public func rename() async -> Bool {
        guard canRename, case .ok(let name) = check else { return false }
        guard let client = status.wmClient() else {
            failure = WmOutcome.notFound.problem
            return false
        }
        renaming = true
        failure = nil
        status.noteOwnerAction()
        let outcome = await client.run(.machineRename(name: name))
        renaming = false
        switch outcome.reply(MachineRenameAnswer.self) {
        case .ok(let answer):
            renamed = (before: current, name: answer.name)
            return true
        case let reply:
            failure = reply.message
            return false
        }
    }

    /// The name the Connection tab shows: the one core answered, until the agent's reading
    /// changes from the one before the rename.
    public func shownName(reading: String?) -> String? {
        guard let renamed, reading == renamed.before else { return reading }
        return renamed.name
    }

    /// The agent wrote a name: once it is not the one before the rename, the reading wins for good.
    public func readingChanged(to reading: String?) {
        if let renamed, reading != renamed.before {
            self.renamed = nil
        }
    }
}
