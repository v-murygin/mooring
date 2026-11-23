import Testing
import WMKit

struct UsageRingTests {
    @Test func usedIsTheRoundedPctClampedTo0To100() {
        #expect(UsageRing.used(pct: 40) == 40)
        #expect(UsageRing.used(pct: 0) == 0)
        #expect(UsageRing.used(pct: 72.4) == 72)
        #expect(UsageRing.used(pct: 72.5) == 73)
        #expect(UsageRing.used(pct: 100) == 100)
        #expect(UsageRing.used(pct: 130) == 100)
        #expect(UsageRing.used(pct: -5) == 0)
    }

    @Test func yellowAt75RedAt90() {
        #expect(UsageRing.tone(used: 0) == .normal)
        #expect(UsageRing.tone(used: 74) == .normal)
        #expect(UsageRing.tone(used: 75) == .low)
        #expect(UsageRing.tone(used: 89) == .low)
        #expect(UsageRing.tone(used: 90) == .critical)
        #expect(UsageRing.tone(used: 100) == .critical)
    }
}
