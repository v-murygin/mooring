# Third-party notices

Code in `panel/web` adapted from other projects, with each project's license.
Every adapted source file starts with an `Adapted from <repo>@<commit> <path> (MIT)` line.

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
| `src/lib/conversation-schema/tool/*.ts` (non-test) | `src/chat/schema/tool/` |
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
- Commit: `8eca0f14ee8833663baa95aab33f57318e35de5e`
- License: MIT

Files taken, byte-identical, from `packages/happy-cli/src/claude/utils/__fixtures__/`:

- `task_sdk.jsonl` -> `src/chat/__fixtures__/task_sdk.jsonl`
- `1-continue-run-ls-tool.jsonl` -> `src/chat/__fixtures__/1-continue-run-ls-tool.jsonl`
- `duplicate-assistant-response.jsonl` -> `src/chat/__fixtures__/duplicate-assistant-response.jsonl`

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
