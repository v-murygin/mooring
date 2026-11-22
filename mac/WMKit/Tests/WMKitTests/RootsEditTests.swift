import Foundation
import Testing
import WMKit

struct RootsEditTests {
    private func folder(_ path: String) -> URL {
        URL(fileURLWithPath: path, isDirectory: true)
    }

    @Test func addingDedupesAndKeepsOrder() {
        let roots = ["/Users/owner/Development", "/Users/owner/Work"]
        let added = RootsEdit.adding(
            [folder("/Users/owner/Notes"), folder("/Users/owner/Work"), folder("/Users/owner/Notes"),
             folder("/Users/owner/Archive")],
            to: roots
        )
        #expect(added == ["/Users/owner/Development", "/Users/owner/Work", "/Users/owner/Notes", "/Users/owner/Archive"])
    }

    @Test func addingAFolderAlreadyListedWithTildeAddsNothing() {
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        let added = RootsEdit.adding([folder(home + "/Development")], to: ["~/Development"])
        #expect(added == ["~/Development"])
    }

    @Test func removingTheLastRootGivesAnEmptyList() {
        #expect(RootsEdit.removing("/Users/owner/Development", from: ["/Users/owner/Development"]) == [])
        #expect(
            RootsEdit.removing("/Users/owner/Work", from: ["/Users/owner/Development", "/Users/owner/Work"])
                == ["/Users/owner/Development"]
        )
    }

    @Test func aPathIsStoredAbsolute() {
        let added = RootsEdit.adding(
            [folder("/Users/owner/Development/../Work/"), URL(fileURLWithPath: "/Users/owner/Notes/.")],
            to: []
        )
        #expect(added == ["/Users/owner/Work", "/Users/owner/Notes"])
    }
}
