# Agents settings: a list and a page per agent

Tether.app's Settings show every coding agent in one place: a short list in the Agents tab, and a page per agent that holds its accounts, its version and its sign-in. The Accounts tab goes away.

## Why

The Agents tab is a stack of tall rows: each agent has a name line, a path or update line, a "Sign In" label, Copy and Open Site buttons, and a raw command such as `codex login` or `hermes model`. The list is long, mostly empty space, and asks the owner to copy commands into Terminal. The Accounts tab repeats the agents a second time (Claude Code, Codex) with cswap details and a menu toggle mixed in. The owner wants to see the agents at a glance and go into one agent for everything about it.

## Goals

- The Agents tab fits the agents in one short list: one line per agent.
- Everything about one agent (accounts, update, sign-in, path, its on/off switch) is on that agent's page.
- Sign-in is a button that opens Terminal with the right command; no command to copy, no site to open.
- Accounts live under their agent; there is no Accounts tab.

## The panel: account choice only where there is a choice

Today the panel shows an Account picker for any agent with an active account, so Hermes, OpenCode and agy get a picker with one entry. The rule becomes: the account choice shows only when the agent has two or more accounts on the Mac (Claude with cswap, Codex with several folders).

- New session (`routes/NewSession.tsx`): the Account row shows only with two or more accounts of the picked agent.
- Resume and Continue as (`components/SessionActions.tsx`): the account select and "Continue as" show only with two or more accounts.
- Session info (`components/SessionInfo.tsx`): every agent shows the session's account and its limits as information; the Mac switch (`AccountSwitch`) stays Claude-only and shows only with two or more accounts.
- `docs/guides/panel.md` says so.

## Non-goals

- No new account capabilities: Claude accounts still come from cswap (switch, sign in again), Codex accounts are still `codex_homes` folders, other agents show the one account they report.
- No change to Telegram.
- No change to how the switch writes `disabled_agents` or how custom agents are saved.

## Approaches considered

1. **A page inside the tab** (chosen): the list pushes the agent's page in the same pane, with a back button, as System Settings and herder do. No extra windows; the familiar Mac pattern.
2. **A separate window or sheet per agent:** the list stays put, but windows pile up and a sheet blocks the rest of Settings.
3. **Keep one long list, trimmed:** fewer lines per row, but accounts and sign-in still have nowhere to go, so the Accounts tab stays.

The owner chose 1.

## Design

### The list (Settings > Agents)

```
● Claude Code   2.1.337            vmurygin@...   ◔ 63%          ›
● Codex         Update -> 0.174    vl.murygin@... ◔ 67%   [on]   ›
● Hermes Agent  Update -> 0.23.6                          [on]   ›
● OpenCode      2.4.5                                     [on]   ›
○ Some agent    Not installed                                    ›
Your agents
● my-acp        my-acp --acp                              [on]   ›
                                                    Add Agent...
```

One row per agent: the status symbol, the name, one short state (the version, "Update -> x", "Not installed", "Not signed in"), the active account and its usage ring when the agent has accounts, the on/off switch (not for Claude Code, not for an agent that is not installed), and a chevron. A click on the row (not on the switch) opens the agent's page. The footer line about what "off" means stays, once, under the list. A skipped `custom_agents` entry shows as a row with its reason.

### The agent's page

```
< Agents           Codex 0.151.0                    [Update to 0.174...]
                                                    [on]
Accounts
  41015200+v-murygin@users.noreply.github.com   Active    5 h 22% · 7 d 67%                  [...]
  /Users/owner/.codex-2   Not signed in                   [Sign In...] [...]
                                                     [Add Account...]
About
  Path      /opt/homebrew/bin/codex
```

- **Header:** name, version, Install or Update (the existing confirm and progress), and the switch.
- **Accounts:** the agent's accounts with rings, usage lines and Active.
  - Claude Code: the cswap accounts with Switch... and Sign In... per account (Sign In for an expired login); "Switch Accounts in the Panel" when this agent cannot switch from the app. Under the accounts, a cswap group: its version, the Auto-switch line when it runs, and Check cswap Access with its result.
  - Codex: the `codex_homes` folders with Sign In..., Make Default (today's Move Up) and Remove; Add Account... chooses a folder (today's Add Folder...).
  - Other agents: their one account, shown, with Sign In....
- **Sign In...** runs `tether accounts signin <agent> <id>` in Terminal (the existing `openSignInInTerminal`), for every built-in agent. The copy lines and Open Site go away from the Agents tab.
- **About:** the path. For a custom agent: the command line, Edit... and Remove....

### What moves

- "Show accounts in the menu" moves to Settings > General.
- cswap moves to Claude Code's page entirely (it serves only Claude's accounts), as its own group under the accounts:
  - Installed: its version, "Auto-switch: on" while it runs, Update... when one is available, Check cswap Access and the check's result.
  - Not installed: one line, "Several Claude accounts: cswap keeps them and switches between them", and Install cswap... (the existing tool confirm and progress). The HIG asks for a clear next step on an empty state, next to what it concerns.
- Settings > Tools no longer lists cswap; its Accounts section goes away. The doctor's cswap fixes (`tool:cswap`, `tool:cswap:update`, `cswap_reads`) open Claude Code's page and start the action there.
- The menu's account rows that opened Settings > Accounts open the agent's page instead.
- The doctor's `open_settings:accounts` becomes `open_settings:agents:<agent>`, which opens that agent's page (`agent/wm_agent/doctor.py`, `DoctorRows`).
- `SettingsTab.accounts` and `AccountsTab` are removed; `SettingsRouter` can open the Agents tab at an agent's page.

## Constraints

- Docs change in the same commit: `docs/guides/mac-app.md` (Settings, Agents, Accounts, the menu), `docs/reference` where the doctor action is named.
- Swift tests run fakes only; the existing WMKit tests for accounts display, doctor rows and settings tabs are updated, not dropped.
- No backward compatibility with an older agent's `open_settings:accounts`: the app and the built-in agent ship together.
- Short dash only; no Prettier.

## Rules for the edge cases

- **The row's one state, first that applies:** Not installed, Not signed in, Update -> x, the version. Not signed in counts only when the agent reports its accounts; an unknown sign-in shows the version.
- **The account in the row:** the active account and its ring whenever the agent reports one (Hermes, OpenCode and agy included); nothing when it reports none.
- **Sign In...:** a button on an account that is not signed in or whose login has expired; on a signed-in account it is in the row's ... menu (sign in again). Codex's Make Default and Remove sit in the same menu.
- **Claude Code without cswap:** the page shows the one account Claude reports, with Sign In... (`tether accounts signin claude 1` works without cswap), and a line that cswap adds more accounts. Before the agent has read the accounts, the section says so.
- **Custom agents:** no Accounts section (`tether accounts signin` knows only the registry's agents). A skipped `custom_agents` entry is a plain row with its reason, no page.

## Left to the builder

- How the pushed page is built (`NavigationStack` inside the tab pane and its size), as long as it reads as one pane with a back button.
- Exact spacing and fonts within the Form style the other tabs use.
- Where the panel-switch line sits on Claude's page.
