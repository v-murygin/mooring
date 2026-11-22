/** `/` and `@` in the composer (spec P4). F9 holds only what every message
 *  goes through; the autocomplete's token helpers come with it in F12. */

/** An `@` token runs from an `@` at the start or after whitespace to the next
 *  whitespace. */
const TRAILING_AT_TOKEN = /(?:^|\s)@\S*$/

/** The message as it is typed into the session: one that ends inside an `@`
 *  token gets a space, so Claude Code's file menu, opened by the typed `@`,
 *  is closed by it rather than taking the Enter that sends. */
export function finalizeMessage(text: string): string {
  return TRAILING_AT_TOKEN.test(text) ? `${text} ` : text
}
