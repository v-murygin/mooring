/** Focus back where it was when a dialog or sheet closes. Radix hands it to
 *  the dialog's Trigger, and the panel opens most of them from state with no
 *  Trigger (the palette, the fork dialog, a confirmation), so focus fell to
 *  the page. This remembers what had focus as it opened and returns there,
 *  unless the caller's own `onCloseAutoFocus` already placed it (prevented
 *  the default) or that element is gone; then Radix's own rule stands.
 *
 *  Radix fires both events on the dialog's own element, so the opener is kept
 *  against that element: no state, and one dialog never reads another's. */
const openers = new WeakMap<EventTarget, HTMLElement>()

export function returnFocus(onOpen?: (event: Event) => void, onClose?: (event: Event) => void) {
  return {
    onOpenAutoFocus(event: Event) {
      // Radix asks before it moves focus in: this is still the opener.
      const active = document.activeElement
      if (event.currentTarget && active instanceof HTMLElement && active !== document.body) {
        openers.set(event.currentTarget, active)
      }
      onOpen?.(event)
    },
    onCloseAutoFocus(event: Event) {
      onClose?.(event)
      const target = event.currentTarget ? openers.get(event.currentTarget) : undefined
      if (event.currentTarget) openers.delete(event.currentTarget)
      if (event.defaultPrevented || !target?.isConnected) return
      event.preventDefault()
      target.focus()
    },
  }
}
