# Telegram

The bot is the phone-sized view of the same sessions and machines. For the web app, see [panel.md](panel.md); a failure message is explained in [troubleshooting.md](troubleshooting.md).

The bot serves the owner's chat only; anything from another chat or user is dropped in silence. A screen is a message you pulled: a button press edits the screen it is on, a command sends a fresh screen at the bottom and deletes the previous command screen. Every press is answered once; a slow one (History reads the Mac) shows a loading line first.

**Commands** (the menu is set at start-up): `/home` counts and shortcuts, `/inbox` sessions that need input, `/sessions` active sessions, `/new` start a session (or send any plain text as the prompt), `/history` continue a past conversation, `/machines` machines, accounts, agent, `/schedules` recurring sessions, `/settings` quiet hours and notifications, `/help`. `/start s<id>` and `/start m<id>` open that session's or machine's card, `/start inbox` the inbox; a bare `/start` is Home.

**Screens.**

- *Home* - counts of sessions needing input, running and idle (by display state, so a session on an offline machine counts as "state unknown"), a line per machine, and a fixed button grid: Needs input, Running, All sessions, History, New session, Machines, Settings, Refresh, and Schedules (n), the count of enabled schedules, on its own row (plain Schedules when core could not list them). A zero count still shows "(0)".
- *Sessions list* - the filters Input, Running, Idle, Active, Ended (its footer has an Archived list), a row of machines to narrow it, pages of eight; a row opens the session card.
- *Session card* - state, machine, account, model, folder, last report, and for a worktree session its branch, or "Worktree kept - has changes" / "Worktree kept" / "Worktree removed". Buttons follow the state: Type and Stop on a live session, the answer buttons of an open dialog, Reply for an `ask`, Resume and Resume with message on an ended one (an external or `tether run` session without a model of its own asks for one first), Archive or Unarchive on an ended one, Schedule on a platform or `tether run` one, Open in panel, Refresh, Back, Machine, Home. Stop asks first, and asking again on the same card sends another stop (a stop the Mac does not take within a minute expires, and the session keeps running). Resume posts only for an ended session: a second tap, or a stale card, re-renders the card with "Already resumed". A session started outside the platform is read-only.
- *Schedules* - see [Schedules](panel.md#schedules).
- *Machines* - the list and a card per machine: agent and cswap versions, accounts with Switch buttons (each asks before switching), its sessions, and, when it has a watchdog, Restart, Stop, Start (each asks first) and Update (asks for the tag). A second Restart pressed from the same card later posts again; a double tap of one Confirm posts once.
- *History* - the machine's recent conversations, read live from the Mac through the panel; Continue starts one as a new platform session (once per card), a conversation already running offers its card, one that ended offers Resume.
- *Settings* - quiet hours (off, 22-08, 23-07, 00-08; in the window every message arrives without sound) and a level per notification kind (including Scheduled runs and Scheduled run missed): normal, silent or off. Needs input, Failed and Machine not responding never go off. Core applies the settings when it claims a notification, so the screen always shows core's own state.

**Prompts.** Some buttons send a message asking for a reply (a force-reply): type into a session, resume with a message, the tag to update an agent to, and the first message of a new session. The prompt's first line is its whole state, so the reply is routed by reading it back; send the reply to that message. A reply to a session notice types into that session, and a reply to an ended session's message gets "cs-N has ended." with [Resume with this message]. A reply that is a single `/word` is typed only when the word is a built-in command of the panel's list; any other (a partial name, a skill) gets "Not sent - /hel is not a built-in command. Add a word after it to send a skill command" (the bot has no skill list). A lone token with a dot, such as `/notes.md`, is text and is typed. In the panel, while the command list is loading or failed, a lone unknown `/word` says "The command list is still loading - try again in a moment". `/model` and `/effort`, with words or not, are never typed: "Change the model with the model chip in the panel - it restarts the session safely".

**What an error line means.**

- "Core is unreachable" (with "not sent", "not stopped", "not resumed" or "settings unchanged") - the bot could not reach core; nothing was done. Retry when core is back.
- "Core refused: ..." - core answered with a refusal and gave its reason; the same text is toasted on an action.
- "Panel is typing - not sent", "<machine> is offline - not sent", "Panel unreachable - not sent" - see [troubleshooting.md](troubleshooting.md).
- "Already sent" - that confirm was already acted on (a double tap); to repeat the action press it again on its card.
- "Already resumed" - the session is no longer ended (a double tap of Resume, or it was resumed elsewhere); the card shows its state now.
- "May not have started - check /sessions" - Continue's request may have reached core without an answer; look in `/sessions` before pressing again.
- "Unknown button" - the button is older than the bot's grammar (an old message); open the screen again.
- "Telegram is busy - try again in Ns" - Telegram rate-limited an edit.