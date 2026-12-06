# Agents Settings Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Settings > Agents becomes a short list of agents, each opening a page with its accounts, update, sign-in and switch (cswap lives on Claude's page); the Accounts tab is removed; the panel offers an account choice only where an agent has two or more accounts.

**Architecture:** The list's rows are computed in WMKit (`AgentListRows`, pure and tested) from the tools report, the account groups and the config. The Agents tab hosts a `NavigationStack` whose root is the list and whose destination is `AgentPage(agent:)`. The router opens the tab at a page through a new `SettingsAction.showAgent`, which the menu and the doctor use instead of the Accounts tab.

**Tech Stack:** SwiftUI (macOS 26), WMKit Swift package with Swift Testing, Python agent (`wm_agent`) with pytest.

**Spec:** [agents-settings.md](agents-settings.md)

## Global Constraints

- Short dash `-` only, never an en or em dash, in code and docs. No Prettier.
- Swift tests run fakes only; never the real `tether`, `cswap`, `claude`, `launchctl` or `codesign`.
- Do not edit `mac/` while `mac/Tether.xcodeproj` is open in Xcode.
- A behaviour change updates its doc in the same commit (`docs/guides/mac-app.md`, `docs/reference/cli.md`, `docs/architecture.md`, `mac/README.md`).
- No backward compatibility with `open_settings:accounts` or `SettingsTab.accounts`.
- Sign-in is `MenuCommands.openSignInInTerminal(agent:id:)` for built-in agents only; custom agents have no Accounts section.
- No AI attribution lines in commits.

## Review Focus

- **The agent has not reported accounts yet** (agent offline, first launch): the list row shows the version, never "Not signed in"; the page's Accounts section says the agent has not read them. Pinned in Task 1.
- **A switch toggled while a config write runs:** switches stay disabled while `config.saving` is set, as today; the click on the switch does not open the page. Checked by hand in Task 6.
- **The doctor link arrives while Settings is closed or a sheet holds the tab:** `SettingsRouter.open(.agents, action: .showAgent("codex"))` waits like other routes and the page opens once the tab shows. Pinned in Task 2.
- **An agent that disappears from the report while its page is open** (uninstalled, custom agent removed): the page pops back to the list. Done in Task 4.
- **Codex with no `codex_homes` and Claude without cswap:** the page shows its one-account or empty state, not a blank section. Pinned in Task 1, shown in Task 5.

---

### Task 1: `AgentListRows` - the list's rows

**Files:**
- Create: `mac/WMKit/Sources/WMKit/Logic/AgentListRows.swift`
- Test: `mac/WMKit/Tests/WMKitTests/AgentListRowsTests.swift`

**Interfaces:**
- Consumes: `ToolRow` (group `agent`), `AccountRow` groups from `AccountsDisplay.groups`, `CustomAgent`, `disabledAgents: [String]`, `ToolRowDisplay.updateLine`.
- Produces:
  ```swift
  public enum AgentListState: Equatable, Sendable {
      case notInstalled
      case notSignedIn
      case update(to: String)      // "0.174.0"
      case version(String?)
  }
  public struct AgentListRow: Equatable, Sendable, Identifiable {
      public let id: String          // "codex", or a custom agent's name
      public let name: String
      public let isCustom: Bool
      public let state: AgentListState
      public let account: AccountRow?   // the active one, else the first
      public let hasSwitch: Bool
      public let isOn: Bool
  }
  public enum AgentListRows {
      public static func make(tools: [ToolRow], accounts: [(agent: String, title: String, rows: [AccountRow])],
                              custom: [CustomAgent], disabled: [String]) -> [AgentListRow]
  }
  ```

- [ ] **Step 1: Write the failing tests**

```swift
@Test func stateOrderNotInstalledFirst()      // found == false -> .notInstalled even with update == .available
@Test func notSignedInBeatsUpdate()          // found, update available, every account signedIn == false -> .notSignedIn
@Test func noAccountsReportedShowsVersion()  // found, no group for the agent -> .version("2.4.5"), account == nil
@Test func updateShowsLatest()               // update == .available, latest "0.174.0" -> .update(to: "0.174.0")
@Test func activeAccountChosen()             // two rows, second active -> account?.id == 2
@Test func claudeHasNoSwitch()               // id "claude" -> hasSwitch == false
@Test func notInstalledHasNoSwitch()         // found == false -> hasSwitch == false
@Test func disabledIsOff()                   // disabled ["hermes"] -> isOn == false for hermes, true for codex
@Test func customAgentsFollowBuiltIns()      // custom ["my-acp"] -> last row, isCustom, hasSwitch, state .version(nil)
@Test func onlyAgentGroupTools()             // a "helper" tool is not a row
```

Build `ToolRow` and `AccountRow` fixtures the way `ToolRowDisplayTests` and `AccountsDisplayTests` do.

- [ ] **Step 2: Run them, expect a compile failure**

Run: `swift test --package-path mac/WMKit --scratch-path mac/build/spm --filter AgentListRowsTests`
Expected: FAIL, `AgentListRows` not found.

- [ ] **Step 3: Implement `AgentListRows.make` in `AgentListRows.swift`**

Order: the agent tools in report order, then custom agents in config order. The state rule is the spec's: not installed, then not signed in (only when the agent has a group and none of its rows is signed in), then an available update with a latest version, then the version. `hasSwitch` is `CustomAgentEdit.hasSwitch(agent:found:)`; a custom agent always has one.

- [ ] **Step 4: Run the tests, expect a pass**

Same command. Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add mac/WMKit/Sources/WMKit/Logic/AgentListRows.swift mac/WMKit/Tests/WMKitTests/AgentListRowsTests.swift
git commit -m "WMKit: the Agents list's rows"
```

### Task 2: Routing to an agent's page; no Accounts tab

**Files:**
- Modify: `mac/WMKit/Sources/WMKit/App/SettingsTab.swift` (drop `accounts`, `shown(cswapFound:)` goes away: every tab always shows)
- Modify: `mac/WMKit/Sources/WMKit/App/SettingsRouter.swift` (add `case showAgent(String)` to `SettingsAction`)
- Modify: `mac/WMKit/Sources/WMKit/Logic/DoctorRows.swift`
- Modify: `mac/WMKit/Sources/WMKit/Logic/MenuRows.swift` (`MenuAccountAction.openSettings` becomes `openAgent(String)`)
- Modify: `mac/WMKit/Sources/WMKit/Contract/DoctorReport.swift` (the doc comment naming `open_settings:<tab>`)
- Test: `DoctorRowsTests.swift`, `MenuAccountsTests.swift`, any test using `SettingsTab.shown` or `.accounts`

**Interfaces:**
- Produces: `SettingsAction.showAgent(String)`; `MenuAccountAction.openAgent(String)`; `DoctorRows.target(forFix:check:)` returns `.open(.agents, .showAgent(id))` for `open_settings:agents:<id>`, `.open(.agents, .checkCswap)` for `tool:cswap` / `cswap_reads`, and `.open(.agents, .runTool(id: "cswap", action: "install"))` / `"update"` for `tool:cswap` and `tool:cswap:update` (every other tool still opens Tools).

- [ ] **Step 1: Change the tests first**

```swift
#expect(DoctorRows.target(forFix: "open_settings:agents:codex", check: "codex_homes") == .open(.agents, .showAgent("codex")))
#expect(DoctorRows.target(forFix: "open_settings:agents", check: "x") == .open(.agents, nil))
#expect(DoctorRows.target(forFix: "open_settings:accounts", check: "x") == nil)
#expect(DoctorRows.target(forFix: "tool:cswap", check: "cswap_reads") == .open(.agents, .checkCswap))
#expect(DoctorRows.target(forFix: "tool:cswap", check: "cswap_found") == .open(.agents, .runTool(id: "cswap", action: "install")))
#expect(DoctorRows.target(forFix: "tool:cswap:update", check: "x") == .open(.agents, .runTool(id: "cswap", action: "update")))
#expect(DoctorRows.target(forFix: "tool:tmux", check: "x") == .open(.tools, .runTool(id: "tmux", action: "install")))
// MenuAccountsTests: a Codex item's action == .openAgent("codex"); Claude without switching == .openAgent("claude")
// SettingsRouterTests: open(.agents, action: .showAgent("codex")) while held -> after release(), tab == .agents and takeAction() == .showAgent("codex")
```

Delete the `SettingsTab.shown(cswapFound:)` tests.

- [ ] **Step 2: Run, expect failures**

Run: `swift test --package-path mac/WMKit --scratch-path mac/build/spm --filter "DoctorRowsTests|MenuAccountsTests|SettingsRouterTests"`
Expected: FAIL.

- [ ] **Step 3: Implement**

`open_settings:` splits on `:`: the first part is the tab, a second non-empty part on `agents` is `.showAgent`. Update every app call site the compiler lists (`SettingsRoot`, `MenuCommands.choose`, `MenuAccounts`), routing `.openAgent(id)` to `showSettings(.agents, action: .showAgent(id))`. `SettingsRoot` drops its `shownTabs` filter and `AccountsTab` from `pane(_:)`; leave the file `AccountsTab.swift` for Task 5 to delete.

- [ ] **Step 4: Run all WMKit tests and the warnings build**

Run: `swift test --package-path mac/WMKit --scratch-path mac/build/spm` and `swift build --package-path mac/WMKit --scratch-path mac/build/spm -Xswiftc -warnings-as-errors`
Expected: PASS, no warnings.

- [ ] **Step 5: Commit**

```bash
git commit -am "WMKit: open an agent's page from the menu and the doctor; no Accounts tab"
```

### Task 3: The doctor names the agent's page

**Files:**
- Modify: `agent/wm_agent/doctor.py` (`_codex_homes`)
- Test: `agent/tests/test_doctor.py` (lines naming `open_settings:accounts`)
- Modify: `docs/reference/cli.md` (the `codex_homes` row), `docs/architecture.md` (Doctor and sign-in)

- [ ] **Step 1: Change the tests**

```python
("codex_homes", "codex_homes", "error", ("action", "open_settings:agents:codex")),
assert result["fix"] == doctor.action("open_settings:agents:codex", "Open Codex Settings")
```

- [ ] **Step 2: Run, expect failures**

Run: `cd agent && uv run pytest tests/test_doctor.py -q`
Expected: 2 failures.

- [ ] **Step 3: Implement**: `action("open_settings:agents:codex", "Open Codex Settings")`; update both docs to name `open_settings:agents:<agent>`.

- [ ] **Step 4: Run the tests and lint** (`agent/README.md` commands: pytest of `test_doctor.py`, `uv run ruff check`). Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git commit -am "Doctor: the Codex folders fix opens Codex's page"
```

### Task 4: The list and the agent's page

**Files:**
- Modify: `mac/Tether/Views/Settings/AgentsTab.swift` (becomes the `NavigationStack` host and the list)
- Create: `mac/Tether/Views/Settings/AgentPage.swift` (header, About, custom agent's Edit and Remove)
- Create: `mac/Tether/Views/Settings/AgentListRowView.swift`

**Interfaces:**
- Consumes: `AgentListRows.make`, `ToolRowView`'s run and confirm machinery (`ToolsStore.step`, `confirmsRun`), `CustomAgentSheet`, `SettingsRouter.takeAction()`.
- Produces: `AgentPage(agent: String)`; the tab handles `.showAgent(id)` (push that page), `.checkCswap` (push `claude`, then run the check) and `.runTool(id: "cswap", ...)` (push `claude`, then start that tool action through the usual confirm) from the router.

- [ ] **Step 1: Build the list.** `Form` with one `AgentListRowView` per row: `ToolStatusIcon`, name, the state as one secondary line, the account's name and `UsageRings` when present, the switch (existing `toggle`), and a chevron. The row is a `NavigationLink(value: row.id)`; the switch keeps its own hit area. Skipped `custom_agents` stay plain rows. Add Agent... and the footer lines stay.
- [ ] **Step 2: Build `AgentPage`.** Sections: a header (name, version, Install or Update through the existing confirm and progress, the switch), Accounts (Task 5 fills it), About (path; for a custom agent the command line, Edit..., Remove...). The page pops when its agent leaves the rows (`onChange` of the row ids).
- [ ] **Step 3: Route.** On appear and on `router.pendingAction` change, take `.showAgent` and `.checkCswap` and set the stack's path.
- [ ] **Step 4: Build the app.** `xcodebuild -project mac/Tether.xcodeproj -scheme Tether -configuration Debug -derivedDataPath mac/build/dd build`. Expected: BUILD SUCCEEDED.
- [ ] **Step 5: Commit** `"Tether.app: the Agents list and a page per agent"`.

### Task 5: Accounts on the agent's page; the Accounts tab goes

**Files:**
- Create: `mac/Tether/Views/Settings/AgentAccountsSection.swift` (Claude's cswap accounts and cswap group, other agents' one account)
- Modify: `mac/Tether/Views/Settings/CodexHomesSection.swift` (renamed in UI: Add Account..., Make Default; Sign In as a button only when not signed in, else in the row's ... menu with Make Default and Remove)
- Move: `AccountRowView` and `ActiveLabelStyle` from `AccountsTab.swift` into `AgentAccountsSection.swift`; delete `AccountsTab.swift`
- Modify: `mac/Tether/Views/Settings/GeneralTab.swift` (Show accounts in the menu)
- Modify: `mac/Tether/Views/Settings/ToolRow.swift` (no `CswapCheckStatus`), `ToolsTab.swift` (cswap and the Accounts section are not listed; `.checkCswap` and cswap's `runTool` are no longer routed here); `ToolGroups` drops the `accounts` section (update `ToolGroupsTests`)
- Modify: `docs/guides/mac-app.md` (Settings list, Agents, Accounts paragraphs folded into Agents, the menu, Tools), `mac/README.md` (Layout row)

- [ ] **Step 1: Claude's accounts.** Rows from `status.accountGroups` for `claude` with Switch... (as `AccountsTab.accountRow` does) and Sign In (`openSignInInTerminal(agent: "claude", id:)`) by the spec's rule; the switch status line; "Switch Accounts in the Panel" when `AccountSwitchText.keepsPanelButton`. Without cswap: the one account and the line "cswap adds more accounts". Below: a cswap group (`CswapGroup` view). Installed: version, "Auto-switch: on" while it runs, Update... when the tools report has one (cswap's `ToolRow` actions through `ToolsStore.step` and `confirmsRun`), Check cswap Access with `CswapCheckStatus`. Not installed: the line "Several Claude accounts: cswap keeps them and switches between them" and Install cswap..., the same tool machinery.
- [ ] **Step 2: Codex** uses `CodexHomesSection` inside the page; **other built-in agents** show their account rows with Sign In by the rule; **custom agents** get no section.
- [ ] **Step 3: Move the menu toggle** to General, delete `AccountsTab.swift`, drop the cswap check from Tools.
- [ ] **Step 4: Update the docs** listed above.
- [ ] **Step 5: Build and test.** The `xcodebuild` build and all WMKit tests. Expected: both pass.
- [ ] **Step 6: Commit** `"Tether.app: accounts live on the agent's page; no Accounts tab"`.

### Task 6: The panel shows the account choice only with two or more accounts

**Files:**
- Modify: `panel/web/src/lib/agents.ts` (add `hasAccountChoice(machine, agent): boolean` - two or more accounts of the agent)
- Modify: `panel/web/src/routes/NewSession.tsx` (`AccountRow`), `panel/web/src/components/SessionActions.tsx` (the resume select and Continue as), `panel/web/src/components/SessionInfo.tsx` (`AccountSwitch` only for Claude with a choice; the Account item stays for everyone)
- Modify: `docs/guides/panel.md`
- Test: the existing tests next to each file (`*.test.tsx`), `lib/agents.test.ts`

- [ ] **Step 1: Write the failing tests**

```ts
it('hasAccountChoice needs two accounts of the agent')        // claude x2 -> true; hermes x1 -> false; codex x2 -> true
it('new session shows no Account row for a one-account agent') // hermes with one active account -> no "Account" label
it('new session shows the Account row for Codex with two folders')
it('session info shows the account of a Hermes session without a switch') // "Account" item present, no switch control
it('resume of a one-account agent has no account select')
```

- [ ] **Step 2: Run, expect failures**: `cd panel/web && npx vitest run src/lib/agents.test.ts src/routes/NewSession.test.tsx src/components/SessionInfo.test.tsx src/components/SessionActions.test.tsx`
- [ ] **Step 3: Implement** with `hasAccountChoice` at each place.
- [ ] **Step 4: Run** `npm test`, `npx tsc -b --force`, `npm run lint` in `panel/web`. Expected: all pass.
- [ ] **Step 5: Commit** `"Panel: the account choice shows only with two or more accounts"`.

### Task 7: Check it

- [ ] **Step 1: Repo-wide checks** `uv run --with pytest pytest tests/ -q`. Expected: PASS (docs and names guards).
- [ ] **Step 2: See it.** Launch the Debug app in fixture mode (`-wmStateDir`, `-wmPath`, `-wmOpenSettings agents`) and screenshot the list and the Codex and Claude pages; check the switch does not open the page, Back returns, and a switch is disabled while a write runs.
- [ ] **Step 3: Fix what the screenshots show, then commit.**
