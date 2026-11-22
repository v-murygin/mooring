import Testing
import WMKit

struct VisibilityRuleTests {
    @Test func turningOffTheLastIconAsks() {
        #expect(VisibilityRule.asksBeforeTurningOff(.menuBar, showInMenuBar: true, showInDock: false))
        #expect(VisibilityRule.asksBeforeTurningOff(.dock, showInMenuBar: false, showInDock: true))
    }

    @Test func turningOffOneOfTwoDoesNotAsk() {
        #expect(!VisibilityRule.asksBeforeTurningOff(.menuBar, showInMenuBar: true, showInDock: true))
        #expect(!VisibilityRule.asksBeforeTurningOff(.dock, showInMenuBar: true, showInDock: true))
    }

    @Test func turningOffAnIconThatIsAlreadyOffDoesNotAsk() {
        #expect(!VisibilityRule.asksBeforeTurningOff(.dock, showInMenuBar: true, showInDock: false))
        #expect(!VisibilityRule.asksBeforeTurningOff(.menuBar, showInMenuBar: false, showInDock: false))
    }

    @Test func aDragThatLeavesNoIconAsksAndCancelRestoresTheMenuBarItem() {
        #expect(VisibilityRule.asksAfterDragOut(showInMenuBar: true, showInDock: false))
        #expect(!VisibilityRule.asksAfterDragOut(showInMenuBar: true, showInDock: true))
        #expect(VisibilityRule.showInMenuBar(after: .cancel))
        #expect(!VisibilityRule.showInMenuBar(after: .hideBoth))
    }

    @Test func bothOffAtLaunchOpensSettings() {
        #expect(VisibilityRule.onLaunch(showInMenuBar: false, showInDock: false) == .general)
        #expect(VisibilityRule.onLaunch(showInMenuBar: true, showInDock: false) == nil)
        #expect(VisibilityRule.onLaunch(showInMenuBar: false, showInDock: true) == nil)
        #expect(VisibilityRule.onLaunch(showInMenuBar: true, showInDock: true) == nil)
    }

    @Test(arguments: [(true, true), (true, false), (false, true), (false, false)])
    func aReopenAlwaysOpensGeneral(showInMenuBar: Bool, showInDock: Bool) {
        #expect(VisibilityRule.onReopen(showInMenuBar: showInMenuBar, showInDock: showInDock) == .general)
    }

    @Test func theBothOffAlertSaysHowToComeBack() {
        #expect(VisibilityRule.bothOffTitle == "Workflow Murygin will have no icon.")
        #expect(
            VisibilityRule.bothOffMessage
                == "To open it again, open it from Applications or Spotlight - it then opens Settings."
        )
        #expect(VisibilityRule.bothOffConfirm == "Hide Both")
        #expect(VisibilityRule.bothOffCancel == "Cancel")
    }
}
