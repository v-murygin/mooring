import Testing
import WMKit

struct UsageRingTests {
    @Test func leftIs100MinusPct() {
        #expect(UsageRing.left(pct: 40) == 60)
        #expect(UsageRing.left(pct: 0) == 100)
        #expect(UsageRing.left(pct: 72.4) == 28)
        #expect(UsageRing.left(pct: 100) == 0)
    }

    @Test func leftStaysInsideZeroToHundred() {
        #expect(UsageRing.left(pct: 130) == 0)
        #expect(UsageRing.left(pct: -5) == 100)
    }

    @Test func yellowUnder25RedUnder10() {
        #expect(UsageRing.tone(left: 100) == .normal)
        #expect(UsageRing.tone(left: 25) == .normal)
        #expect(UsageRing.tone(left: 24) == .low)
        #expect(UsageRing.tone(left: 10) == .low)
        #expect(UsageRing.tone(left: 9) == .critical)
        #expect(UsageRing.tone(left: 0) == .critical)
    }
}
