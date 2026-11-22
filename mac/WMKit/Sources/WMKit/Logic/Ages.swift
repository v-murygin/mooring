import Foundation

/// Times as the menu and Settings say them: "7 s ago", "12 min", "since 10:42".
public enum Ages {
    /// Whole seconds, minutes, hours or days, rounded down; a time ahead of `to` is 0 s.
    public static func duration(from start: Date, to end: Date) -> String {
        let seconds = max(0, Int(end.timeIntervalSince(start)))
        switch seconds {
        case ..<60: return "\(seconds) s"
        case ..<3600: return "\(seconds / 60) min"
        case ..<86400: return "\(seconds / 3600) h"
        default: return "\(seconds / 86400) d"
        }
    }

    public static func ago(_ date: Date, now: Date) -> String {
        duration(from: date, to: now) + " ago"
    }

    /// The 24-hour clock time, "14:00".
    public static func clock(_ date: Date, timeZone: TimeZone = .current) -> String {
        format(date, "HH:mm", timeZone)
    }

    /// "since 10:42" today, "since Nov 21, 10:42" on another day.
    public static func since(_ date: Date, now: Date, timeZone: TimeZone = .current) -> String {
        "since " + moment(date, now: now, timeZone: timeZone)
    }

    /// "10:42" today, "Nov 21, 10:42" on another day.
    public static func moment(_ date: Date, now: Date, timeZone: TimeZone = .current) -> String {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = timeZone
        if calendar.isDate(date, inSameDayAs: now) {
            return clock(date, timeZone: timeZone)
        }
        return format(date, "MMM d, HH:mm", timeZone)
    }

    private static func format(_ date: Date, _ pattern: String, _ timeZone: TimeZone) -> String {
        let formatter = DateFormatter()
        formatter.locale = Locale(identifier: "en_US_POSIX")
        formatter.timeZone = timeZone
        formatter.dateFormat = pattern
        return formatter.string(from: date)
    }
}
