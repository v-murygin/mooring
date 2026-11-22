import Testing
import WMKit

struct SemVerTests {
    @Test func parsesPlainAndTaggedVersions() {
        #expect(SemVer("0.5.0") == SemVer(0, 5, 0))
        #expect(SemVer("v0.12.3") == SemVer(0, 12, 3))
        #expect(SemVer("0.5.0")?.description == "0.5.0")
        #expect(SemVer(0, 5, 0).tag == "v0.5.0")
    }

    @Test func rejectsAnythingElse() {
        for text in ["", "0.5", "0.5.0.1", "v", "0.5.x", "1.0.0-rc1", " 0.5.0", "0.5.0\n", "-1.0.0"] {
            #expect(SemVer(text) == nil, "\(text)")
        }
    }

    @Test func comparesNumericallyFieldByField() {
        #expect(SemVer(0, 4, 1) < SemVer(0, 5, 0))
        #expect(SemVer(0, 5, 0) < SemVer(0, 10, 0))
        #expect(SemVer(0, 9, 9) < SemVer(1, 0, 0))
        #expect(SemVer(0, 5, 1) > SemVer(0, 5, 0))
        #expect(!(SemVer(0, 5, 0) < SemVer(0, 5, 0)))
    }
}
