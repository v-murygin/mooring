# Third-party notices

Code in `panel/web` adapted from other projects, with each project's license.
Every adapted source file starts with an `Adapted from <repo>@<commit> <path> (MIT)` line.

The font at the end is not adapted code: it is a font package used as a
dependency and redistributed, as its woff2 files, in the built panel
(`dist/assets`), so its OFL-1.1 notice travels with it. The sans face is the
system UI font and is not shipped.

## claude-code-viewer

- Repository: https://github.com/d-kimuson/claude-code-viewer
- Commit: `9367cf006be9965c954e6cd36526f2195dce67ea` (2026-08-18)
- License: MIT

Files taken (upstream prefix `CL` = `src/web/app/projects/[projectId]/sessions/[sessionId]/components/conversationList`):

| Upstream | Here |
|---|---|
| `src/lib/conversation-schema/index.ts` | `src/chat/schema/index.ts` |
| `src/lib/conversation-schema/content/*.ts` (non-test) | `src/chat/schema/content/` |
| `src/lib/conversation-schema/entry/*.ts` (non-test) | `src/chat/schema/entry/` |
| `src/lib/conversation-schema/message/*.ts` | `src/chat/schema/message/` |
| `CL/toolVisualizers/{BashVisualizer,EditVisualizer,ReadVisualizer,TodoWriteVisualizer,TaskVisualizer,ToolResultStatusBanner}.tsx` | `src/chat/render/tools/` (`extractOutputInfo` of `ToolResultStatusBanner.tsx` in `outputInfo.ts`) |
| `CL/toolVisualizers/{types,constants,index}.ts` | `src/chat/render/tools/` |
| `CL/{ToolInputOneLine,AssistantConversationContent,SummaryConversationContent}.tsx` | `src/chat/render/` |
| `CL/conversationRows.ts` (row keys) | `src/chat/model.ts` |

```
MIT License

Copyright (c) 2025 Claude Code Viewer

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Happy

- Repository: https://github.com/slopus/happy
- License: MIT (the same `LICENSE` at both commits below; text at the end of this section)

### Test fixtures

- Commit: `8eca0f14ee8833663baa95aab33f57318e35de5e`

Files taken, byte-identical, from `packages/happy-cli/src/claude/utils/__fixtures__/`:

- `task_sdk.jsonl` -> `src/chat/__fixtures__/task_sdk.jsonl`
- `1-continue-run-ls-tool.jsonl` -> `src/chat/__fixtures__/1-continue-run-ls-tool.jsonl`
- `duplicate-assistant-response.jsonl` -> `src/chat/__fixtures__/duplicate-assistant-response.jsonl`

### The app's look, layout and flows

- Commit: `b5acacffc1a6b1a8643c565e1b8a14aa8369ea81` (2026-11-05), the last commit
  with the React Native / web app (`packages/happy-app`), removed upstream by
  `e46a907d2`.

Happy's files are React Native; nothing is copied verbatim into this DOM app,
but structure, logic and constants are adapted closely, so each file below
starts with one `Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 <path> (MIT)`
line per source (a `/* */` comment in CSS). Under `src/chat/render/**` an
existing claude-code-viewer line stays first and the Happy line goes second.

Upstream prefix `HA` = `packages/happy-app/sources`.

| Here | Adapted from |
|---|---|
| `src/index.css` (tokens, reduced-motion shimmer) | `HA/theme.ts`, `HA/theme.css` |
| `tailwind.config.js` (`pulse-dot`, `shimmer`) | `HA/components/StatusDot.tsx`, `HA/theme.css` |
| `src/components/ui/button.tsx` (`pill`, `quiet`, `icon-sm`) | `HA/components/RoundButton.tsx`, `HA/components/tools/PermissionFooter.tsx` |
| `src/components/ItemGroup.tsx` | `HA/components/ItemGroup.tsx`, `HA/components/Item.tsx` |
| `src/components/ProjectAvatar.tsx` | `HA/components/entityColor.ts` |
| `src/components/ShimmerText.tsx` | `HA/components/ShimmerText.web.tsx` |
| `src/components/Lamp.tsx` | `HA/components/StatusDot.tsx` |
| `src/lib/listTime.ts` | `HA/utils/sessionListTimestamp.ts` |
| `src/lib/composerAction.ts` | `HA/components/agentInputPrimaryAction.ts` |
| `src/lib/attention.ts` | `HA/components/web/FaviconPermissionIndicator.tsx`, `HA/utils/web/faviconGenerator.ts` |
| `src/components/Sidebar.tsx` | `HA/components/SidebarView.tsx`, `HA/components/SidebarNavigator.tsx` |
| `src/components/AppNav.tsx` | `HA/components/TabBar.tsx`, `HA/components/SidebarView.tsx` |
| `src/routes/Sessions.tsx` | `HA/components/SessionsList.tsx`, `HA/components/EmptyMainScreen.tsx` |
| `src/components/SessionRow.tsx` | `HA/components/FlatSessionRow.tsx`, `HA/utils/flatSessionRowPresentation.ts`, `HA/components/SessionActionsPopover.tsx` |
| `src/routes/Session.tsx` | `HA/-session/SessionView.tsx` |
| `src/components/SessionInfo.tsx` | `HA/app/(app)/session/[id]/info.tsx` |
| `src/components/SessionHeader.tsx` | `HA/components/ChatHeaderView.tsx` |
| `src/components/ControlStrip.tsx` | `HA/components/AgentInput.tsx`, `HA/components/AgentQuestionBanner.tsx` |
| `src/components/composer/ContextGauge.tsx` | `HA/components/AgentInput.tsx` |
| `src/components/composer/ModeModelChips.tsx` | `HA/components/AgentInput.tsx` |
| `src/components/composer/TodoBar.tsx` | `HA/components/AgentGoalBar.tsx` |
| `src/components/AnswerButtons.tsx` | `HA/components/tools/PermissionFooter.tsx`, `HA/components/tools/views/InlineQuestionForm.tsx` |
| `src/routes/NewSession.tsx` | `HA/app/(app)/new/index.tsx`, `HA/components/AgentInput.tsx` |
| `src/routes/Machines.tsx` | `HA/app/(app)/machine/[id].tsx` |
| `src/components/UsageMeter.tsx` | `HA/components/usage/UsageBar.tsx` |
| `src/routes/Settings.tsx` | `HA/components/SettingsView.tsx` |
| `src/components/ThemeToggle.tsx` | `HA/app/(app)/settings/appearance.tsx` |
| `src/chat/render/Trace.tsx` | `HA/components/tools/ToolView.tsx` |
| `src/chat/render/AssistantConversationContent.tsx` (second line, under its claude-code-viewer header) | `HA/components/tools/ToolView.tsx` |
| `src/chat/render/ConversationItemView.tsx` | `HA/components/MessageView.tsx` |
| `src/chat/render/Divider.tsx` | `HA/components/MessageView.tsx` |
| `src/chat/render/RunSummary.tsx` | `HA/components/tools/views/TaskView.tsx` |

```
MIT License

Copyright (c) 2026 Happy Coder Contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## JetBrains Mono

- Font: JetBrains Mono, variable (wght axis), from the npm package
  `@fontsource-variable/jetbrains-mono` 5.3.0 (https://fontsource.org/fonts/jetbrains-mono)
- Upstream: https://github.com/JetBrains/JetBrainsMono
- License: SIL Open Font License 1.1
- Used: imported in `src/main.tsx`; Vite emits the woff2 files into `dist/assets`.

Copyright 2020 The JetBrains Mono Project Authors (https://github.com/JetBrains/JetBrainsMono)

### SIL Open Font License 1.1 (applies to the font above)

```
This Font Software is licensed under the SIL Open Font License, Version 1.1.
This license is copied below, and is also available with a FAQ at:
http://scripts.sil.org/OFL


-----------------------------------------------------------
SIL OPEN FONT LICENSE Version 1.1 - 26 February 2007
-----------------------------------------------------------

PREAMBLE
The goals of the Open Font License (OFL) are to stimulate worldwide
development of collaborative font projects, to support the font creation
efforts of academic and linguistic communities, and to provide a free and
open framework in which fonts may be shared and improved in partnership
with others.

The OFL allows the licensed fonts to be used, studied, modified and
redistributed freely as long as they are not sold by themselves. The
fonts, including any derivative works, can be bundled, embedded,
redistributed and/or sold with any software provided that any reserved
names are not used by derivative works. The fonts and derivatives,
however, cannot be released under any other type of license. The
requirement for fonts to remain under this license does not apply
to any document created using the fonts or their derivatives.

DEFINITIONS
"Font Software" refers to the set of files released by the Copyright
Holder(s) under this license and clearly marked as such. This may
include source files, build scripts and documentation.

"Reserved Font Name" refers to any names specified as such after the
copyright statement(s).

"Original Version" refers to the collection of Font Software components as
distributed by the Copyright Holder(s).

"Modified Version" refers to any derivative made by adding to, deleting,
or substituting -- in part or in whole -- any of the components of the
Original Version, by changing formats or by porting the Font Software to a
new environment.

"Author" refers to any designer, engineer, programmer, technical
writer or other person who contributed to the Font Software.

PERMISSION & CONDITIONS
Permission is hereby granted, free of charge, to any person obtaining
a copy of the Font Software, to use, study, copy, merge, embed, modify,
redistribute, and sell modified and unmodified copies of the Font
Software, subject to the following conditions:

1) Neither the Font Software nor any of its individual components,
in Original or Modified Versions, may be sold by itself.

2) Original or Modified Versions of the Font Software may be bundled,
redistributed and/or sold with any software, provided that each copy
contains the above copyright notice and this license. These can be
included either as stand-alone text files, human-readable headers or
in the appropriate machine-readable metadata fields within text or
binary files as long as those fields can be easily viewed by the user.

3) No Modified Version of the Font Software may use the Reserved Font
Name(s) unless explicit written permission is granted by the corresponding
Copyright Holder. This restriction only applies to the primary font name as
presented to the users.

4) The name(s) of the Copyright Holder(s) or the Author(s) of the Font
Software shall not be used to promote, endorse or advertise any
Modified Version, except to acknowledge the contribution(s) of the
Copyright Holder(s) and the Author(s) or with their explicit written
permission.

5) The Font Software, modified or unmodified, in part or in whole,
must be distributed entirely under this license, and must not be
distributed under any other license. The requirement for fonts to
remain under this license does not apply to any document created
using the Font Software.

TERMINATION
This license becomes null and void if any of the above conditions are
not met.

DISCLAIMER
THE FONT SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND,
EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO ANY WARRANTIES OF
MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT
OF COPYRIGHT, PATENT, TRADEMARK, OR OTHER RIGHT. IN NO EVENT SHALL THE
COPYRIGHT HOLDER BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY,
INCLUDING ANY GENERAL, SPECIAL, INDIRECT, INCIDENTAL, OR CONSEQUENTIAL
DAMAGES, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING
FROM, OUT OF THE USE OR INABILITY TO USE THE FONT SOFTWARE OR FROM
OTHER DEALINGS IN THE FONT SOFTWARE.
```
