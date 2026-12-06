/** `/` and `@` in the composer: the token under the caret, what
 *  accepting a suggestion makes of the text, and what every message goes
 *  through before it is typed. */

/** An `@` token runs from an `@` at the start or after whitespace to the next
 *  whitespace. */
const TRAILING_AT_TOKEN = /(?:^|\s)@\S*$/

/** Claude Code takes a slash command only at the start of its input. */
const SLASH_TOKEN = /^\/[\w:.-]*/

/** The token the caret is in: `start` is its `/` or `@`, `end` the index after
 *  its last character, `query` what is typed between the sign and the caret. */
export type Token = { kind: '/' | '@'; start: number; end: number; query: string }

/** The `/` or `@` token the caret sits in, or null. A `/` counts only at
 *  position 0 (`/` + `[\w:.-]*`); an `@` needs the start or whitespace before
 *  it, so `me@example.com` is no token. */
export function activeToken(text: string, caret: number): Token | null {
  const slash = SLASH_TOKEN.exec(text)
  if (slash && caret >= 1 && caret <= slash[0].length) {
    return { kind: '/', start: 0, end: slash[0].length, query: text.slice(1, caret) }
  }
  let start = caret
  while (start > 0 && !/\s/.test(text[start - 1])) start--
  if (text[start] !== '@' || caret === start) return null
  let end = caret
  while (end < text.length && !/\s/.test(text[end])) end++
  return { kind: '@', start, end, query: text.slice(start + 1, caret) }
}

/** The text with `token` replaced by the accepted `choice` (a command name or
 *  a path, without its sign) and where the caret goes. A command or a file
 *  ends in a space (one already there is reused, never doubled); a folder ends
 *  in `/` and no space, so its children can be picked next. */
export function applyChoice(
  text: string,
  token: Token,
  choice: string,
  isDir: boolean,
): { text: string; caret: number } {
  const rest = text.slice(token.end)
  const name = isDir ? `${choice.replace(/\/+$/, '')}/` : choice
  const inserted = `${token.kind}${name}`
  const head = text.slice(0, token.start) + inserted
  if (isDir) return { text: head + rest, caret: head.length }
  if (/^\s/.test(rest)) return { text: head + rest, caret: head.length + 1 }
  return { text: `${head} ${rest}`, caret: head.length + 1 }
}

/** The message as it is typed into the session: one that ends inside an `@`
 *  token gets a space, so Claude Code's file menu, opened by the typed `@`,
 *  is closed by it rather than taking the Enter that sends. */
export function finalizeMessage(text: string): string {
  return TRAILING_AT_TOKEN.test(text) ? `${text} ` : text
}

/** A message that is one `/name` and nothing else (trailing whitespace aside), as
 *  `name` without its `/`; null for any other message. Claude Code completes such a
 *  name to its menu's top entry on Enter (`/hel` ran `/help`), so only an exact command
 *  name may be sent this way. A token with a dot is no command (command names never have
 *  one): `/notes.md` is text and is sent as typed. */
export function loneCommand(text: string): string | null {
  const match = /^\/([\w:-]*)\s*$/.exec(text)
  return match ? match[1] : null
}

/** `/model` or `/effort`, any case, with words after it or not, once trimmed. Typed,
 *  either saves the Mac's default model or effort, so neither is ever sent:
 *  the model chip changes this session's model without saving the Mac's default. */
export function savesDefaultModel(text: string): boolean {
  return /^\/(model|effort)(\s|$)/i.test(text.trim())
}
