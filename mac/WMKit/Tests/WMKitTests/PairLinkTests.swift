import Foundation
import Testing
import WMKit

struct PairLinkTests {
    private func link(server: String = "https://agents.murygin.app", code: String = "ABCD2345") -> URL {
        var parts = URLComponents()
        parts.scheme = "wm-murygin"
        parts.host = "pair"
        parts.queryItems = [
            URLQueryItem(name: "server", value: server), URLQueryItem(name: "code", value: code),
        ]
        return parts.url!
    }

    @Test func theBuiltInServerAndAValidCodeFillTheSheet() {
        let result = PairLink.parse(link())

        #expect(result == .success(PairDraft(server: AppIdentity.builtInServer, code: "ABCD2345")))
    }

    @Test func theLinkThePanelBuildsIsAccepted() {
        let url = URL(string: "wm-murygin://pair?server=https%3A%2F%2Fagents.murygin.app&code=XYZW6789")!

        #expect(PairLink.parse(url)
            == .success(PairDraft(server: AppIdentity.builtInServer, code: "XYZW6789")))
    }

    @Test func anotherHostIsRefused() {
        let result = PairLink.parse(link(server: "https://agents.example.com"))

        #expect(result == .failure(.anotherServer(host: "agents.example.com")))
        #expect(PairLinkRefusal.anotherServer(host: "agents.example.com").message
            == "This link cannot pair this Mac: it names another server (agents.example.com). "
            + "Pair by hand in Settings > Connection.")
    }

    @Test(arguments: [
        "https://agents.murygin.app:8443",
        "https://agents.murygin.app/",
        "https://agents.murygin.app/api",
        "http://agents.murygin.app",
        "https://owner@agents.murygin.app",
        "https://owner:secret@agents.murygin.app",
        "https://agents.murygin.app?next=1",
        "https://agents.murygin.app#top",
        "https://agents.murygin.app.example.com",
        "agents.murygin.app",
    ])
    func aPortAPathHttpAUserPartOrAQueryOnTheServerIsRefused(server: String) {
        guard case .failure(.anotherServer) = PairLink.parse(link(server: server)) else {
            Issue.record("accepted \(server)")
            return
        }
    }

    @Test func theRefusalNamesTheServerAsWritten() {
        #expect(PairLink.parse(link(server: "http://agents.murygin.app"))
            == .failure(.anotherServer(host: "http://agents.murygin.app")))
        #expect(PairLink.parse(link(server: "https://agents.murygin.app:8443"))
            == .failure(.anotherServer(host: "https://agents.murygin.app:8443")))
    }

    @Test func aServerTextWithLineBreaksIsShownOnOneLine() {
        let result = PairLink.parse(link(server: "https://agents.murygin.app/\n\nClick Pair\u{7}"))

        #expect(result == .failure(.anotherServer(host: "https://agents.murygin.app/  Click Pair ")))
    }

    @Test func anUpperCaseHostIsTheBuiltInServer() {
        #expect(PairLink.parse(link(server: "https://AGENTS.murygin.app"))
            == .success(PairDraft(server: AppIdentity.builtInServer, code: "ABCD2345")))
    }

    @Test(arguments: [
        "ABCD234", "ABCD23456", "", "ABCD234O", "ABCD2341", "ABCD 345", "ÀBCD2345", "ABCD-345",
    ])
    func aShortCodeOrOneOutsideTheAlphabetIsRefused(code: String) {
        #expect(PairLink.parse(link(code: code)) == .failure(.badCode))
        #expect(PairLinkRefusal.badCode.message
            == "This link cannot pair this Mac: the code is not a pairing code. "
            + "Pair by hand in Settings > Connection.")
    }

    @Test(arguments: [
        "wm-murygin://unpair?server=https%3A%2F%2Fagents.murygin.app&code=ABCD2345",
        "wm-murygin://pair/now?server=https%3A%2F%2Fagents.murygin.app&code=ABCD2345",
        "https://agents.murygin.app/pair?server=https%3A%2F%2Fagents.murygin.app&code=ABCD2345",
        "wm-murygin://pair",
        "wm-murygin://pair?code=ABCD2345",
        "wm-murygin://pair?server=https%3A%2F%2Fagents.murygin.app"
            + "&server=https%3A%2F%2Fother.app&code=ABCD2345",
    ])
    func anotherUrlPathIsNotAPairingLink(text: String) {
        #expect(PairLink.parse(URL(string: text)!) == .failure(.notAPairingLink))
        #expect(PairLinkRefusal.notAPairingLink.message
            == "This link cannot pair this Mac: it is not a pairing link. "
            + "Pair by hand in Settings > Connection.")
    }

    @Test func aLowerCaseCodeIsSentUpperCase() {
        #expect(PairLink.parse(link(code: "abcd2345"))
            == .success(PairDraft(server: AppIdentity.builtInServer, code: "ABCD2345")))
        #expect(PairLink.code("  xyzw6789 ") == "XYZW6789")
        #expect(PairLink.code("xyzw678") == nil)
    }
}
