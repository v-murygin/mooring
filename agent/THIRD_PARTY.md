# Third-party code

## slopus/happy

`wm_agent/claude_paths.py` (`encode_project`, `project_dir_for`, `config_dir`) is adapted from
`packages/happy-cli/src/claude/utils/path.ts` at commit
`42d90b4c786b3bcff6111b363ff8fe3fbc42b4f2` of https://github.com/slopus/happy.

`wm_agent/adapters/codex.py` (the Codex app-server client: `initialize` with
`experimentalApi`, the turn's model, effort, approval policy and sandbox policy on `turn/start`,
approvals keyed by thread, turn and item, a second approval for one item) is adapted from
`packages/happy-cli/src/codex/codexAppServerClient.ts` at commit
`7ae2baae0edf04aaebb135f131f1b0f5e703f24b`, its mode table (`CODEX_MODE`) from
`packages/happy-cli/src/codex/executionPolicy.ts` at commit
`07732a9752ad6aa59031ebad6939762473ad7017`, and `wm_agent/adapters/codex_items.py` (Codex's
thread items as chat items) from `packages/happy-cli/src/codex/utils/sessionProtocolMapper.ts`
at commit `6d0f9265e8382852659d0c09443b2899c4b06409`, of https://github.com/slopus/happy.

`wm_agent/adapters/acp.py` (the client side of an ACP agent: the config options set after the
session opens, the agent's own mode and model changes, its available commands) is adapted from
`packages/happy-cli/src/agent/acp/AcpBackend.ts` at commit
`ad2052b78bca43fdfde5b10ac220a572a87419d1`, and `wm_agent/adapters/acp_items.py` (a chunk
continuing the open text item, a tool call merged by its id, a plan as a todo list) from
`packages/happy-cli/src/agent/acp/sessionUpdateHandlers.ts` at commit
`3ef6aa25b5383fa5bfac7cd877059ef3b39a9bdb`, of https://github.com/slopus/happy.

Test fixtures taken byte-identical from `packages/happy-cli/src/claude/utils/__fixtures__/` at
commit `8eca0f14ee8833663baa95aab33f57318e35de5e` (the same license):

- `task_sdk.jsonl` -> `tests/fixtures/claude/transcripts/task_sdk.jsonl`
- `1-continue-run-ls-tool.jsonl` -> `tests/fixtures/claude/transcripts/1-continue-run-ls-tool.jsonl`
- `duplicate-assistant-response.jsonl` ->
  `tests/fixtures/claude/transcripts/duplicate-assistant-response.jsonl`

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

## d-kimuson/claude-code-viewer

`wm_agent/adapters/claude_items.py` (the merge of an assistant response written over several
lines, the pairing of tool results with their calls, the placing of subagent lines and the
labels of system entries) is adapted, by way of the panel's former browser parser, from
`src/web/app/projects/[projectId]/sessions/[sessionId]/components/conversationList/conversationRows.ts`
at commit `9367cf006be9965c954e6cd36526f2195dce67ea` of https://github.com/d-kimuson/claude-code-viewer.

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

## herder-sh/herder

`wm_agent/adapters/claude.py` (the Claude control protocol: `initialize`, `can_use_tool`
approvals and questions, cancelled requests, error answers to unhandled requests, Claude's
modes mapped back) is adapted from `crates/herder-adapters/src/claude/mod.rs`, and its
handling of safety checks in `full` (`dangerous_removal`) from
`crates/herder-adapters/src/claude/session.rs`, at commit
`497cad0250eba8575721f75997c717a8a0294b6d` of https://github.com/herder-sh/herder.

`wm_agent/devrecord.py` (`mooring dev record` and `mooring dev redact`: the fixture's record
format, the recorder between a terminal and the child, and the redactor's default token and email
patterns) is adapted from `crates/herder-adapters/src/record.rs` and
`crates/herder-adapters/src/fixture.rs`, and `tests/fakes_codex.py` (the replay of a fixture that
compares sent lines as JSON without the `ignore_keys`) from `fixture.rs`, at the same commit.

`wm_agent/adapters/classify.py` (an agent error's class from its text: the limit, auth and
transient phrases) is adapted from `crates/herder-adapters/src/acp/classify.rs` at commit
`45d5fe4fb16d8d026830e88a5f193c69cfe8a28c`, and in `wm_agent/adapters/codex.py` the turn's end
(open approvals voided, a failed turn classed by its `codexErrorInfo`), the usage windows named by
their length, a reasoning item's text and the tool items' output from
`crates/herder-adapters/src/codex/session.rs` and `crates/herder-adapters/src/codex/mod.rs` at
commit `48340d37baea85d44f30ae3465342f61c789706a`, of https://github.com/herder-sh/herder.

`wm_agent/adapters/acp_profiles.py` (one data-only profile per ACP agent: the program and its
arguments, the variables every launch sets and the login variables it removes) is adapted from
`crates/herder-adapters/src/acp/profile.rs` at commit `9602a7f7c618346313aa25dc5b119a5b098bd442`
of https://github.com/herder-sh/herder.

`wm_agent/adapters/acp.py` (the ACP session: `initialize`, then `session/new`, `session/resume`,
`session/load` or `session/fork`, the prompt and its stop reason, `session/cancel` answering the
open permission requests cancelled, the permission options picked by kind) and
`wm_agent/adapters/acp_items.py` (the `session/update` kinds handled) are adapted from
`crates/herder-adapters/src/acp/session.rs` at commit `9602a7f7c618346313aa25dc5b119a5b098bd442`
of https://github.com/herder-sh/herder.

```
                                 Apache License
                           Version 2.0, January 2004
                        http://www.apache.org/licenses/

   TERMS AND CONDITIONS FOR USE, REPRODUCTION, AND DISTRIBUTION

   1. Definitions.

      "License" shall mean the terms and conditions for use, reproduction,
      and distribution as defined by Sections 1 through 9 of this document.

      "Licensor" shall mean the copyright owner or entity authorized by
      the copyright owner that is granting the License.

      "Legal Entity" shall mean the union of the acting entity and all
      other entities that control, are controlled by, or are under common
      control with that entity. For the purposes of this definition,
      "control" means (i) the power, direct or indirect, to cause the
      direction or management of such entity, whether by contract or
      otherwise, or (ii) ownership of fifty percent (50%) or more of the
      outstanding shares, or (iii) beneficial ownership of such entity.

      "You" (or "Your") shall mean an individual or Legal Entity
      exercising permissions granted by this License.

      "Source" form shall mean the preferred form for making modifications,
      including but not limited to software source code, documentation
      source, and configuration files.

      "Object" form shall mean any form resulting from mechanical
      transformation or translation of a Source form, including but
      not limited to compiled object code, generated documentation,
      and conversions to other media types.

      "Work" shall mean the work of authorship, whether in Source or
      Object form, made available under the License, as indicated by a
      copyright notice that is included in or attached to the work
      (an example is provided in the Appendix below).

      "Derivative Works" shall mean any work, whether in Source or Object
      form, that is based on (or derived from) the Work and for which the
      editorial revisions, annotations, elaborations, or other modifications
      represent, as a whole, an original work of authorship. For the purposes
      of this License, Derivative Works shall not include works that remain
      separable from, or merely link (or bind by name) to the interfaces of,
      the Work and Derivative Works thereof.

      "Contribution" shall mean any work of authorship, including
      the original version of the Work and any modifications or additions
      to that Work or Derivative Works thereof, that is intentionally
      submitted to Licensor for inclusion in the Work by the copyright owner
      or by an individual or Legal Entity authorized to submit on behalf of
      the copyright owner. For the purposes of this definition, "submitted"
      means any form of electronic, verbal, or written communication sent
      to the Licensor or its representatives, including but not limited to
      communication on electronic mailing lists, source code control systems,
      and issue tracking systems that are managed by, or on behalf of, the
      Licensor for the purpose of discussing and improving the Work, but
      excluding communication that is conspicuously marked or otherwise
      designated in writing by the copyright owner as "Not a Contribution."

      "Contributor" shall mean Licensor and any individual or Legal Entity
      on behalf of whom a Contribution has been received by Licensor and
      subsequently incorporated within the Work.

   2. Grant of Copyright License. Subject to the terms and conditions of
      this License, each Contributor hereby grants to You a perpetual,
      worldwide, non-exclusive, no-charge, royalty-free, irrevocable
      copyright license to reproduce, prepare Derivative Works of,
      publicly display, publicly perform, sublicense, and distribute the
      Work and such Derivative Works in Source or Object form.

   3. Grant of Patent License. Subject to the terms and conditions of
      this License, each Contributor hereby grants to You a perpetual,
      worldwide, non-exclusive, no-charge, royalty-free, irrevocable
      (except as stated in this section) patent license to make, have made,
      use, offer to sell, sell, import, and otherwise transfer the Work,
      where such license applies only to those patent claims licensable
      by such Contributor that are necessarily infringed by their
      Contribution(s) alone or by combination of their Contribution(s)
      with the Work to which such Contribution(s) was submitted. If You
      institute patent litigation against any entity (including a
      cross-claim or counterclaim in a lawsuit) alleging that the Work
      or a Contribution incorporated within the Work constitutes direct
      or contributory patent infringement, then any patent licenses
      granted to You under this License for that Work shall terminate
      as of the date such litigation is filed.

   4. Redistribution. You may reproduce and distribute copies of the
      Work or Derivative Works thereof in any medium, with or without
      modifications, and in Source or Object form, provided that You
      meet the following conditions:

      (a) You must give any other recipients of the Work or
          Derivative Works a copy of this License; and

      (b) You must cause any modified files to carry prominent notices
          stating that You changed the files; and

      (c) You must retain, in the Source form of any Derivative Works
          that You distribute, all copyright, patent, trademark, and
          attribution notices from the Source form of the Work,
          excluding those notices that do not pertain to any part of
          the Derivative Works; and

      (d) If the Work includes a "NOTICE" text file as part of its
          distribution, then any Derivative Works that You distribute must
          include a readable copy of the attribution notices contained
          within such NOTICE file, excluding those notices that do not
          pertain to any part of the Derivative Works, in at least one
          of the following places: within a NOTICE text file distributed
          as part of the Derivative Works; within the Source form or
          documentation, if provided along with the Derivative Works; or,
          within a display generated by the Derivative Works, if and
          wherever such third-party notices normally appear. The contents
          of the NOTICE file are for informational purposes only and
          do not modify the License. You may add Your own attribution
          notices within Derivative Works that You distribute, alongside
          or as an addendum to the NOTICE text from the Work, provided
          that such additional attribution notices cannot be construed
          as modifying the License.

      You may add Your own copyright statement to Your modifications and
      may provide additional or different license terms and conditions
      for use, reproduction, or distribution of Your modifications, or
      for any such Derivative Works as a whole, provided Your use,
      reproduction, and distribution of the Work otherwise complies with
      the conditions stated in this License.

   5. Submission of Contributions. Unless You explicitly state otherwise,
      any Contribution intentionally submitted for inclusion in the Work
      by You to the Licensor shall be under the terms and conditions of
      this License, without any additional terms or conditions.
      Notwithstanding the above, nothing herein shall supersede or modify
      the terms of any separate license agreement you may have executed
      with Licensor regarding such Contributions.

   6. Trademarks. This License does not grant permission to use the trade
      names, trademarks, service marks, or product names of the Licensor,
      except as required for reasonable and customary use in describing the
      origin of the Work and reproducing the content of the NOTICE file.

   7. Disclaimer of Warranty. Unless required by applicable law or
      agreed to in writing, Licensor provides the Work (and each
      Contributor provides its Contributions) on an "AS IS" BASIS,
      WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or
      implied, including, without limitation, any warranties or conditions
      of TITLE, NON-INFRINGEMENT, MERCHANTABILITY, or FITNESS FOR A
      PARTICULAR PURPOSE. You are solely responsible for determining the
      appropriateness of using or redistributing the Work and assume any
      risks associated with Your exercise of permissions under this License.

   8. Limitation of Liability. In no event and under no legal theory,
      whether in tort (including negligence), contract, or otherwise,
      unless required by applicable law (such as deliberate and grossly
      negligent acts) or agreed to in writing, shall any Contributor be
      liable to You for damages, including any direct, indirect, special,
      incidental, or consequential damages of any character arising as a
      result of this License or out of the use or inability to use the
      Work (including but not limited to damages for loss of goodwill,
      work stoppage, computer failure or malfunction, or any and all
      other commercial damages or losses), even if such Contributor
      has been advised of the possibility of such damages.

   9. Accepting Warranty or Additional Liability. While redistributing
      the Work or Derivative Works thereof, You may choose to offer,
      and charge a fee for, acceptance of support, warranty, indemnity,
      or other liability obligations and/or rights consistent with this
      License. However, in accepting such obligations, You may act only
      on Your own behalf and on Your sole responsibility, not on behalf
      of any other Contributor, and only if You agree to indemnify,
      defend, and hold each Contributor harmless for any liability
      incurred by, or claims asserted against, such Contributor by reason
      of your accepting any such warranty or additional liability.

   END OF TERMS AND CONDITIONS

   APPENDIX: How to apply the Apache License to your work.

      To apply the Apache License to your work, attach the following
      boilerplate notice, with the fields enclosed by brackets "[]"
      replaced with your own identifying information. (Don't include
      the brackets!)  The text should be enclosed in the appropriate
      comment syntax for the file format. We also recommend that a
      file or class name and description of purpose be included on the
      same "printed page" as the copyright notice for easier
      identification within third-party archives.

   Copyright [yyyy] [name of copyright owner]

   Licensed under the Apache License, Version 2.0 (the "License");
   you may not use this file except in compliance with the License.
   You may obtain a copy of the License at

       http://www.apache.org/licenses/LICENSE-2.0

   Unless required by applicable law or agreed to in writing, software
   distributed under the License is distributed on an "AS IS" BASIS,
   WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
   See the License for the specific language governing permissions and
   limitations under the License.
```
