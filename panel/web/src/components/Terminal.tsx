import { useEffect, useRef, useState } from 'react'
import { Terminal as XTerm } from '@xterm/xterm'
import { FitAddon } from '@xterm/addon-fit'
import '@xterm/xterm/css/xterm.css'

import { Loading } from '@/components/Loading'
import { Notice } from '@/components/Notice'
import { Section } from '@/components/Section'
import { Button } from '@/components/ui/button'
import { toneText } from '@/lib/tone'
import type { Connection, SessionSocket } from '@/lib/sessionSocket'

/** One tmux pane, live, over the screen's `SessionSocket`.
 *  A screen mounts this only for a session that has a live tmux pane; a
 *  terminal box with no pane behind it is a black rectangle that means
 *  nothing, and this component has no way to tell that apart from a quiet
 *  session on its own, so it does not try.
 *
 *  The socket is the screen's, not this component's: one connection per screen
 *  carries the pane, the writer claim and the control strip's keys, so the
 *  terminal and the strip can never disagree about who holds the keyboard. The
 *  socket reconnects on its own, and this component is where that is SAID: a
 *  dropped connection shows the disconnected notice until a new one opens. A
 *  reconnect that looked like nothing would turn a dead channel back into
 *  something that LOOKS like a quiet session, which is the one reading the
 *  notice below must never allow.
 */
export function Terminal({ socket }: { socket: SessionSocket }) {
  const containerRef = useRef<HTMLDivElement | null>(null)
  const termRef = useRef<XTerm | null>(null)
  const [phase, setPhase] = useState<Connection>('connecting')
  const [claimed, setClaimed] = useState(false)
  // Set by the panel when ANOTHER viewer took the keyboard off this tab after
  // the idle lapse (`relay.claim_writer`). It is the difference between "you
  // let it go" and "somebody else has it now", and the tab cannot infer it: to
  // this side both arrive as the same `writer: false`.
  const [taken, setTaken] = useState(false)

  useEffect(() => {
    // Read-only from the first frame, not just from the first render: nothing
    // typed before a `claim` reply arrives may reach the socket.
    const term = new XTerm({ convertEol: true, disableStdin: true, cursorBlink: true })
    const fit = new FitAddon()
    term.loadAddon(fit)
    if (containerRef.current) term.open(containerRef.current)
    fit.fit()
    termRef.current = term

    const onWindowResize = () => fit.fit()
    window.addEventListener('resize', onWindowResize)

    // Both a drop and a refusal mean the same thing to a viewer - the window
    // went dark - and neither means the session did. The session, its machine
    // and core live on the other side of a socket this tab does not control.
    const offConnection = socket.onConnection(setPhase)
    const offBytes = socket.onTerminal((bytes) => term.write(bytes))
    const offClaim = socket.onClaim(({ writer, taken }) => {
      setClaimed(writer)
      setTaken(taken)
    })

    // The claim gate is the socket's (`sendKeys` sends only while this
    // connection holds the claim and is open), so a keystroke from a
    // non-writer never leaves the tab, and the gate is written once.
    const dataSub = term.onData((text) => { socket.sendKeys(text) })
    const resizeSub = term.onResize(({ cols, rows }) => {
      // Claim-gated, exactly like a keystroke, and for a reason that is easy to
      // get backwards: the pane is SHARED. One tmux window backs the session, every
      // viewer of it, and whatever is building inside it - so a resize is not a
      // statement about this tab's window, it reflows the writer's screen and
      // the running command's output. The relay drops a non-writer's resize for
      // the same reason; sending it anyway would only let this tab watch its
      // geometry vanish into a socket.
      //
      // The cost, named rather than hidden: a read-only viewer whose browser
      // window is a different shape sees the pane's wrapping, not its own.
      // Fitting the DISPLAY to the pane instead of the pane to the display is
      // the real answer and is not this slice.
      socket.sendResize(cols, rows)
    })

    return () => {
      window.removeEventListener('resize', onWindowResize)
      offConnection()
      offBytes()
      offClaim()
      dataSub.dispose()
      resizeSub.dispose()
      term.dispose()
    }
    // A screen never swaps the socket under a mounted Terminal without a new
    // mount; everything else here is refs and setters, stable across renders.
  }, [socket])

  // The one place `disableStdin` is written after construction, so local echo
  // follows the claim exactly, not just the outgoing send above: without this
  // a non-writer would see its own typing appear on screen and vanish nowhere,
  // which reads as a slow terminal rather than as someone else's keyboard.
  useEffect(() => {
    if (termRef.current) termRef.current.options.disableStdin = !claimed
  }, [claimed])

  return (
    // `Section`, not a hand-rolled eyebrow row: on a screen this block sits
    // between real Sections, so a private copy of their header markup is the
    // one that can drift.
    //
    // `boxed={false}` because the black pane below is already its own object,
    // and a PanelCard around it would nest two containers at the same rung of
    // the elevation ladder. The key bar is not here: it lives in the screen's
    // `ControlStrip`, under every tab, so the page has exactly one.
    //
    // Section owns no outer margin, and neither does this: the screen that
    // composes it owns the rhythm between its blocks, and a component carrying
    // its own would double up wherever the parent already spaces its children.
    <Section
      title="Terminal"
      boxed={false}
      action={
        <div className="flex items-center gap-2 text-meta">
          {claimed ? (
            <>
              <span className={toneText.good}>you have the keyboard</span>
              {/* "Release keyboard" and not "Release", so the two states of the
                  one control read as a pair rather than as two controls. */}
              <Button size="sm" variant="outline" onClick={() => socket.release()}>
                Release keyboard
              </Button>
            </>
          ) : (
            <>
              {/* Naming the reason, because the keystrokes this tab sent after
                  losing the claim went nowhere: "read only" alone reads as a
                  state it chose. */}
              <span className={taken ? toneText.warn : 'text-muted-foreground'}>
                {taken ? 'another viewer took the keyboard' : 'read only'}
              </span>
              <Button
                size="sm"
                variant="outline"
                disabled={phase !== 'open'}
                onClick={() => { void socket.claim() }}
              >
                Claim keyboard
              </Button>
            </>
          )}
        </div>
      }
    >
      {/* A blank black rectangle looks identical whether the session is quiet or
          the socket is gone - this is the one place that difference is on
          screen at all, so it stays visible even while claimed. The two are
          drawn apart on purpose: connecting is a wait and is announced
          politely, a dead socket is a refusal and interrupts. */}
      {phase === 'connecting' && <Loading level="block" what="connecting" />}
      {phase === 'closed' && (
        <Notice tone="bad">disconnected - the session keeps going; this window is reconnecting</Notice>
      )}
      {/* Still black - a terminal is black - but a rung of the elevation ladder
          rather than the only filled block on the screen. */}
      <div ref={containerRef} className="h-64 rounded-md border border-border bg-black p-1" />
    </Section>
  )
}
