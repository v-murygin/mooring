public enum RingTone: Equatable, Sendable {
    case normal
    case low
    case critical
}

/// Plan usage drawn as what is used.
public enum UsageRing {
    /// Percent used of a window that is `pct` used, 0...100.
    public static func used(pct: Double) -> Int {
        Int(min(max(pct.rounded(), 0), 100))
    }

    /// Yellow from 75 used, red from 90.
    public static func tone(used: Int) -> RingTone {
        switch used {
        case 90...: .critical
        case 75...: .low
        default: .normal
        }
    }
}
