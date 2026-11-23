import Foundation
import Observation

/// Whether a closed lid puts this Mac to sleep, as `tether status` last read it.
public enum LidState: Sendable, Equatable {
    case sleeps
    case awake
    case unknown

    public var canEnable: Bool { self == .sleeps }
    public var canUndo: Bool { self == .awake }
}

/// Turns the lid sleep setting on and off through the administrator prompt. Each change asks;
/// the state is always the live reading, never a remembered one.
@MainActor
@Observable
public final class LidSleep {
    /// The confirm is up; the system prompt comes only after it is accepted.
    public private(set) var confirming = false
    public private(set) var working = false
    /// Why the last change did not happen; nil after a cancel or a success.
    public private(set) var message: String?

    @ObservationIgnored private let sleepDisabled: @MainActor () -> Bool?
    @ObservationIgnored private let reread: @MainActor () async -> Bool?
    @ObservationIgnored private let runner: any AdminScriptRunning

    /// `sleepDisabled` is the current reading; `reread` takes a fresh one after a script ran.
    public init(
        sleepDisabled: @escaping @MainActor () -> Bool?, runner: any AdminScriptRunning,
        reread: @escaping @MainActor () async -> Bool?
    ) {
        self.sleepDisabled = sleepDisabled
        self.runner = runner
        self.reread = reread
    }

    public var state: LidState {
        switch sleepDisabled() {
        case true?: .awake
        case false?: .sleeps
        case nil: .unknown
        }
    }

    public func askToEnable() {
        guard state.canEnable, !working else { return }
        message = nil
        confirming = true
    }

    public func cancelConfirm() {
        confirming = false
    }

    /// Runs the change the confirm asked for; without the confirm nothing runs.
    public func confirmEnable() async {
        guard confirming else { return }
        confirming = false
        await change(LidScripts.disableSleep, wanted: true)
    }

    /// Turning sleep back on is the safe direction: it goes straight to the system prompt.
    public func undo() async {
        guard state.canUndo else { return }
        await change(LidScripts.enableSleep, wanted: false)
    }

    private func change(_ script: String, wanted: Bool) async {
        guard !working else { return }
        working = true
        message = nil
        let result = await runner.run(script)
        switch result {
        case .cancelled:
            break
        case .failed(let text):
            message = LidText.changeFailed(text)
        case .done(let said):
            if await reread() != wanted { message = LidText.notChanged(said) }
        }
        working = false
    }
}
