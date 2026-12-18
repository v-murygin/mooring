import Observation
import ServiceManagement

/// The app's login item. `SMAppService` is the truth: the status is read again on every
/// appearance and after every change, never kept from an earlier read.
@MainActor
@Observable
final class LoginItem {
    private(set) var status: SMAppService.Status
    /// Why the last change failed.
    private(set) var problem: String?
    /// Only the owner's own build registers a login item; a fixture never does.
    let canChange: Bool

    init(canChange: Bool) {
        self.canChange = canChange
        status = SMAppService.mainApp.status
    }

    var isOn: Bool { status == .enabled || status == .requiresApproval }

    func refresh() {
        status = SMAppService.mainApp.status
    }

    func set(_ on: Bool) {
        guard canChange else { return }
        do {
            if on {
                try SMAppService.mainApp.register()
            } else {
                try SMAppService.mainApp.unregister()
            }
            problem = nil
        } catch {
            problem = error.localizedDescription
        }
        refresh()
    }
}
