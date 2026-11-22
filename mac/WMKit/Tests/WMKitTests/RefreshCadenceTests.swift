import Testing
import WMKit

struct RefreshCadenceTests {
    @Test func theFilesEvery5SecondsWhileVisibleAnd30WhileClosed() {
        #expect(RefreshCadence.files(visible: true) == .seconds(5))
        #expect(RefreshCadence.files(visible: false) == .seconds(30))
    }

    @Test func wmStatusEvery10SecondsWhileVisibleAnd60WhileClosed() {
        #expect(RefreshCadence.wmStatus(visible: true) == .seconds(10))
        #expect(RefreshCadence.wmStatus(visible: false) == .seconds(60))
    }

    @Test func theToolsRescanWhileWaitingIsEvery5Seconds() {
        #expect(RefreshCadence.toolsRescan == .seconds(5))
    }
}
