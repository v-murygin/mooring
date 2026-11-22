public enum RingTone: Equatable, Sendable {
    case normal
    case low
    case critical
}

/// Plan usage drawn as what is left.
public enum UsageRing {
    /// Percent left of a window that is `pct` used, 0...100.
    public static func left(pct: Double) -> Int {
        Int(min(max((100 - pct).rounded(), 0), 100))
    }

    /// Yellow under 25 left, red under 10.
    public static func tone(left: Int) -> RingTone {
        switch left {
        case ..<10: .critical
        case ..<25: .low
        default: .normal
        }
    }
}
