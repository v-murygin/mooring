/** Put `text` on the clipboard. True when the browser took it, false when it
 *  refused or has no clipboard (an insecure context, a denied permission): a
 *  refusal must never look like a copy, so every Copy key says so. */
export async function copyText(text: string): Promise<boolean> {
  try {
    if (!navigator.clipboard) return false
    await navigator.clipboard.writeText(text)
    return true
  } catch {
    return false
  }
}
