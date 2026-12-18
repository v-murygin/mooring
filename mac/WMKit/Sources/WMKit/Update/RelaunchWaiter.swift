import Darwin
import Foundation
import UserNotifications

/// Opens the app again once this process is gone. An `open` sent right after the pid vanished
/// failed with LaunchServices -600 on macOS 27.2 (a reopen event to the dead instance), so the
/// waiter waits a second, opens with `-n` and tries three times.
public enum RelaunchWaiter {
    /// The only script; the pid and the path are argv items, never part of it.
    public static let script = "while /bin/kill -0 \"$1\" 2>/dev/null; do /bin/sleep 0.2; done; /bin/sleep 1; "
        + "for t in 1 2 3; do /usr/bin/open -n \"$2\" && exit 0; /bin/sleep 2; done; exit 1"

    public static func argv(pid: Int32, bundle: URL) -> [String] {
        ["/bin/sh", "-c", script, "sh", String(pid), bundle.path]
    }

    /// Spawns the waiter in its own session, so it outlives the app; it inherits no descriptor.
    public static func spawn(pid: Int32, bundle: URL) throws {
        let argv = argv(pid: pid, bundle: bundle)
        var attributes: posix_spawnattr_t?
        posix_spawnattr_init(&attributes)
        defer { posix_spawnattr_destroy(&attributes) }
        posix_spawnattr_setflags(&attributes, Int16(POSIX_SPAWN_SETSID | POSIX_SPAWN_CLOEXEC_DEFAULT))
        var actions: posix_spawn_file_actions_t?
        posix_spawn_file_actions_init(&actions)
        defer { posix_spawn_file_actions_destroy(&actions) }
        for descriptor: Int32 in [0, 1, 2] {
            posix_spawn_file_actions_addopen(
                &actions, descriptor, "/dev/null", descriptor == 0 ? O_RDONLY : O_WRONLY, 0
            )
        }
        let arguments = argv.map { strdup($0) } + [nil]
        let environment = [
            strdup("PATH=/usr/bin:/bin:/usr/sbin:/sbin"), strdup("HOME=" + NSHomeDirectory()), nil,
        ]
        defer { (arguments + environment).forEach { free($0) } }
        var child: pid_t = 0
        let status = posix_spawn(&child, argv[0], &actions, &attributes, arguments, environment)
        guard status == 0 else { throw BundleSwapError(code: status) }
    }
}

/// Says the app did not come back after an update. Scheduled before the app quits and removed by
/// the new app first thing, so it shows only when the relaunch failed.
@MainActor
public protocol RelaunchNoticing: AnyObject {
    func schedule(version: SemVer) async
    func clear()
}

/// The calls the notice makes on `UNUserNotificationCenter`.
public protocol RelaunchNoticeCenter: NotificationRequestAdding {
    func removePendingNotificationRequests(withIdentifiers identifiers: [String])
}

extension UNUserNotificationCenter: RelaunchNoticeCenter {}

@MainActor
public final class RelaunchNotice: RelaunchNoticing {
    public nonisolated static let id = "app-update-relaunch"
    public nonisolated static let delay: TimeInterval = 30

    private let center: any RelaunchNoticeCenter

    public init(center: any RelaunchNoticeCenter) {
        self.center = center
    }

    public nonisolated static func request(version: SemVer) -> UNNotificationRequest {
        let content = UNMutableNotificationContent()
        content.title = "Mooring did not open again"
        content.body = "Mooring \(version) is installed. Open it from the Applications folder."
        let trigger = UNTimeIntervalNotificationTrigger(timeInterval: delay, repeats: false)
        return UNNotificationRequest(identifier: id, content: content, trigger: trigger)
    }

    /// Returns once the system has the request, so quitting right after cannot lose it.
    public func schedule(version: SemVer) async {
        let center = center
        await withCheckedContinuation { (done: CheckedContinuation<Void, Never>) in
            center.add(Self.request(version: version)) { _ in done.resume() }
        }
    }

    public func clear() {
        center.removePendingNotificationRequests(withIdentifiers: [Self.id])
        center.removeDeliveredNotifications(withIdentifiers: [Self.id])
    }
}

/// Keeps the notice instead of scheduling it: fixture mode.
@MainActor
public final class RecordingRelaunchNotice: RelaunchNoticing {
    public private(set) var recorded: [String] = []

    public init() {}

    public func schedule(version: SemVer) async {
        recorded.append("schedule \(version)")
    }

    public func clear() {
        recorded.append("clear")
    }
}
