import Foundation
import os
import UserNotifications

/// Where health notices go: the system's notification center, or a recorder.
public protocol NotificationPosting: Sendable {
    func post(_ notice: HealthNotice) async
    /// Takes notices with these ids out of Notification Center.
    func withdraw(_ ids: [String]) async
}

/// The two calls the poster makes on `UNUserNotificationCenter`.
public protocol NotificationRequestAdding: AnyObject {
    func add(_ request: UNNotificationRequest, withCompletionHandler completionHandler: (@Sendable (Error?) -> Void)?)
    func removeDeliveredNotifications(withIdentifiers identifiers: [String])
}

extension UNUserNotificationCenter: NotificationRequestAdding {}

/// Posts to the notification center: no sound, and the notice's id as both the request id
/// and the thread, so a newer notice of a kind replaces the older one in one thread.
@MainActor
public final class NotificationCenterPoster: NotificationPosting {
    nonisolated static let opensKey = "opens"

    private let center: any NotificationRequestAdding

    public init(center: any NotificationRequestAdding) {
        self.center = center
    }

    public func post(_ notice: HealthNotice) async {
        center.add(Self.request(for: notice)) { error in
            if let error {
                Self.logger.error("notice \(notice.id, privacy: .public) not posted: \(error, privacy: .public)")
            }
        }
    }

    public func withdraw(_ ids: [String]) async {
        center.removeDeliveredNotifications(withIdentifiers: ids)
    }

    public nonisolated static func request(for notice: HealthNotice) -> UNNotificationRequest {
        let content = UNMutableNotificationContent()
        content.title = notice.title
        content.body = notice.body
        content.sound = nil
        content.threadIdentifier = notice.id
        content.userInfo = [opensKey: notice.opens.rawValue]
        return UNNotificationRequest(identifier: notice.id, content: content, trigger: nil)
    }

    /// The tab a clicked notice opens; Agent when it names none.
    public nonisolated static func tab(from userInfo: [AnyHashable: Any]) -> SettingsTab {
        (userInfo[opensKey] as? String).flatMap(SettingsTab.init) ?? .agent
    }

    private nonisolated static let logger = Logger(
        subsystem: Bundle.main.bundleIdentifier ?? AppIdentity.bundleID, category: "notices"
    )
}

/// Keeps the notices instead of showing them: fixture mode and tests.
public actor RecordingPoster: NotificationPosting {
    public private(set) var posted: [HealthNotice] = []
    public private(set) var withdrawn: [String] = []

    public init() {}

    public func post(_ notice: HealthNotice) {
        posted.append(notice)
    }

    public func withdraw(_ ids: [String]) {
        withdrawn += ids
    }
}

/// Shows notices while the app is in front too, and hands a click's tab to `onOpen`.
public final class NotificationResponder: NSObject, UNUserNotificationCenterDelegate, Sendable {
    private let onOpen: @MainActor @Sendable (SettingsTab) -> Void

    public init(onOpen: @escaping @MainActor @Sendable (SettingsTab) -> Void) {
        self.onOpen = onOpen
    }

    public func userNotificationCenter(
        _ center: UNUserNotificationCenter,
        willPresent notification: UNNotification
    ) async -> UNNotificationPresentationOptions {
        [.banner, .list]
    }

    public func userNotificationCenter(
        _ center: UNUserNotificationCenter,
        didReceive response: UNNotificationResponse
    ) async {
        let tab = NotificationCenterPoster.tab(from: response.notification.request.content.userInfo)
        await onOpen(tab)
    }
}
