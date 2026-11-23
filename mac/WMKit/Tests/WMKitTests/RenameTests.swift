import Foundation
import Testing
@testable import WMKit

@MainActor
@Suite(.timeLimit(.minutes(1)))
struct RenameTests {
    private let home = URL(fileURLWithPath: "/Users/owner", isDirectory: true)
    private let state = TempFolder()

    /// A wm that answers status and `machine rename` from files beside it.
    private func fakeWm(renameExit: Int32 = 0) throws -> FakeWm {
        let fake = try FakeWm("""
            case "$1" in
              status) cat "$DIR/status.json" ;;
              machine) cat "$DIR/rename.json"; exit \(renameExit) ;;
            esac
            """)
        try fake.answer(try ContractFiles.text("wm-status-v1.json"), as: "status.json")
        var answer = try ContractFiles.object("wm-machine-rename-v1.json")
        answer["name"] = "Studio"
        try fake.answer(String(decoding: try ContractFiles.json(answer), as: UTF8.self), as: "rename.json")
        return fake
    }

    private func flow(_ fake: FakeWm) async -> RenameFlow {
        let client = WmClient(wm: fake.url, home: home, user: "owner", sshAuthSock: nil, timeout: { _ in .seconds(8) })
        let status = StatusStore(stateDir: state.url, client: client, isAlive: { _ in true })
        await status.refresh()
        return RenameFlow(status: status)
    }

    @Test func trimmedEmptyOrUnchangedDisablesRename() async throws {
        #expect(NameRule.check("   ", current: "MacBook") == .empty)
        #expect(NameRule.check("", current: nil) == .empty)
        #expect(NameRule.check("  MacBook\n", current: "MacBook") == .unchanged)
        #expect(NameRule.check(" Studio ", current: "MacBook") == .ok("Studio"))
        // Python's str.strip() also strips the information separators U+001C to U+001F.
        #expect(NameRule.check("\u{1C}Studio\u{3000}", current: nil) == .ok("Studio"))
        #expect(NameRule.check("\u{200B}Studio", current: nil) == .ok("\u{200B}Studio"))

        let flow = await flow(try fakeWm())
        flow.begin(current: "MacBook")
        #expect(flow.text == "MacBook")
        #expect(!flow.canRename)
        flow.text = "  "
        #expect(!flow.canRename)
        flow.text = "Studio"
        #expect(flow.canRename)
    }

    @Test func theLimitCountsUnicodeScalarsLikeCore() {
        let family = String(repeating: "\u{1F468}\u{200D}\u{1F469}\u{200D}\u{1F467}\u{200D}\u{1F466}", count: 15)
        #expect(family.count == 15)
        #expect(family.unicodeScalars.count == 105)

        #expect(NameRule.check(family, current: nil) == .tooLong)
        #expect(NameRule.check(String(repeating: "a", count: 100), current: nil)
            == .ok(String(repeating: "a", count: 100)))
        #expect(NameRule.check(String(repeating: "a", count: 101), current: nil) == .tooLong)
        #expect(NameRule.message(.tooLong) == "Use at most 100 characters.")
        #expect(NameRule.message(.ok("a")) == nil)
    }

    @Test func coresErrorStaysUnderTheField() async throws {
        let fake = try fakeWm(renameExit: 1)
        try fake.answer(
            #"{"v":1,"ok":false,"error":{"code":"name_taken","message":"Another machine already has this name"}}"#,
            as: "rename.json"
        )
        let flow = await flow(fake)
        flow.begin(current: "MacBook")
        flow.text = "Studio"

        let renamed = await flow.rename()

        #expect(!renamed)
        #expect(flow.failure == "Another machine already has this name")
        #expect(flow.text == "Studio")
        #expect(flow.shownName(reading: "MacBook") == "MacBook")
        #expect(fake.calls().contains("machine|rename|Studio|--json|"))
        flow.text = "Studio 2"
        #expect(flow.failure == nil)
        #expect(flow.canRename)
    }

    @Test func successShowsTheAnswersNameAtOnce() async throws {
        let fake = try fakeWm()
        let flow = await flow(fake)
        flow.begin(current: "MacBook")
        flow.text = " Studio Mac "

        let renamed = await flow.rename()

        #expect(renamed)
        #expect(flow.failure == nil)
        #expect(fake.calls().contains("machine|rename|Studio Mac|--json|"))
        #expect(flow.shownName(reading: "MacBook") == "Studio")
        // The agent's reading wins once it has moved on, also when the panel names it back.
        #expect(flow.shownName(reading: "Panel name") == "Panel name")
        flow.readingChanged(to: "Studio")
        #expect(flow.shownName(reading: "MacBook") == "MacBook")
    }

    @Test func agent05ShowsRenameInThePanelWithTheMachineLink() throws {
        let old = try ContractDecoder.make().decode(WmStatus.self, from: ContractFiles.data("wm-status-0.5-v1.json"))
        let new = try ContractDecoder.make().decode(WmStatus.self, from: ContractFiles.data("wm-status-v1.json"))
        let shown = ConnectionDisplay.evaluate(wm: old, agent: nil, agentFile: .unknown, now: Date())

        #expect(RenameOffer.evaluate(old, display: shown)
            == .inPanel(URL(string: "https://agents.murygin.app/machines?machine=3")!))
        #expect(RenameOffer.evaluate(new, display: shown) == .rename)
        #expect(RenameOffer.inPanelTitle == "Rename in the Panel")

        var notPaired = try ContractFiles.object("wm-status-v1.json")
        notPaired["paired"] = false
        let unpaired = try ContractDecoder.make().decode(WmStatus.self, from: ContractFiles.json(notPaired))
        #expect(RenameOffer.evaluate(unpaired, display: shown) == .none)
    }
}
