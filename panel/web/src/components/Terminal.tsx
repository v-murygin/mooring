import { useEffect, useRef, useState } from 'react'
import { Terminal as XTerm } from '@xterm/xterm'
import { FitAddon } from '@xterm/addon-fit'
import '@xterm/xterm/css/xterm.css'

import { Loading } from '@/components/Loading'
import { Notice } from '@/components/Notice'
import { Section } from '@/components/Section'
import { Button } from '@/components/ui/button'
import { toneText } from '@/lib/tone'
import { TerminalKeys } from './TerminalKeys'
import { socketUrl } from '@/api/client'

type Phase = 'connecting' | 'open' | 'disconnected'

/** One tmux pane, live - `WS /ws/session/{session}`.
 *  Task.tsx mounts this only for a task that HAS a live session; a terminal
 *  box for a task with no session behind it is a black rectangle that means
 *  nothing, and this component has no way to tell that apart from a quiet run
 *  on its own, so it does not try.
 *
 *  Owns exactly one socket for its own mounted lifetime - opened here, closed
 *  on unmount, never retried. A silent reconnect loop is the failure this
 *  component exists to rule out: it would turn a dead channel back into
 *  something that LOOKS like a quiet run, which is the one reading the
 *  disconnected banner below must never allow.
 */
export function Terminal({ session }: { session: string }) {
  const containerRef = useRef<HTMLDivElement | null>(null)
  const termRef = useRef<XTerm | null>(null)
  const wsRef = useRef<WebSocket | null>(null)
  const [phase, setPhase] = useState<Phase>('connecting')
  const [claimed, setClaimed] = useState(false)
  // Set by the panel when ANOTHER viewer took the keyboard off this tab after
  // the idle lapse (`relay.claim_writer`). It is the difference between "you
  // let it go" and "somebody else has it now", and the tab cannot infer it: to
  // this side both arrive as the same `writer: false`.
  const [taken, setTaken] = useState(false)

  // term.onData is wired once, on mount, into a closure that outlives every
  // render - it needs the CURRENT claim, not the one that was live when the
  // socket was opened, or a `release` would leave keystrokes leaking to a
  // session that no longer gave this tab the keyboard.
  const claimedRef = useRef(false)
  useEffect(() => { claimedRef.current = claimed }, [claimed])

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

    const ws = new WebSocket(socketUrl('/ws/session/' + session))
    wsRef.current = ws
    setPhase('connecting')

    ws.onopen = () => setPhase('open')
    // Both mean the same thing to a viewer - the window went dark - and
    // neither means the run did. Dispatch, the session and the queue live on
    // the other side of a socket this tab does not control.
    ws.onclose = () => setPhase('disconnected')
    ws.onerror = () => setPhase('disconnected')
    ws.onmessage = (event) => {
      const frame = parseFrame(event.data)
      if (!frame) return
      if (frame.t === 'out' && typeof frame.b64 === 'string') {
        term.write(decodeBytes(frame.b64))
      } else if (frame.t === 'claim') {
        // The frame is the only truth about the claim - this tab never assumes
        // it still holds one, because the panel can hand it to a second viewer
        // without this tab asking anything.
        setClaimed(frame.writer === true)
        setTaken(frame.writer !== true && frame.taken === true)
      }
    }

    const dataSub = term.onData((text) => {
      // Dropped client-side too, not just by the relay (which also drops a
      // non-writer's frame): sending it anyway would let a viewer watch its
      // own keystrokes vanish into a socket instead of never leaving the tab.
      if (claimedRef.current && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ t: 'keys', text }))
      }
    })
    const resizeSub = term.onResize(({ cols, rows }) => {
      // Claim-gated, exactly like a keystroke, and for a reason that is easy to
      // get backwards: the pane is SHARED. One tmux window backs the run, every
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
      if (claimedRef.current && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ t: 'resize', cols, rows }))
      }
    })

    return () => {
      window.removeEventListener('resize', onWindowResize)
      dataSub.dispose()
      resizeSub.dispose()
      ws.close()
      term.dispose()
    }
    // session is the only prop and Task.tsx never changes it under a mounted
    // Terminal (a new session gets a new task route); everything else here is
    // refs and setters, stable across renders.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [session])

  // The one place `disableStdin` is written after construction, so local echo
  // follows the claim exactly, not just the outgoing send above: without this
  // a non-writer would see its own typing appear on screen and vanish nowhere,
  // which reads as a slow terminal rather than as someone else's keyboard.
  useEffect(() => {
    if (termRef.current) termRef.current.options.disableStdin = !claimed
  }, [claimed])

  function claim() {
    wsRef.current?.send(JSON.stringify({ t: 'claim' }))
  }
  function release() {
    wsRef.current?.send(JSON.stringify({ t: 'release' }))
  }
  // The same frame and the same guard as `term.onData`, deliberately: a key bar
  // on a second channel would need the claim gate written twice, and the two
  // copies would drift.
  function sendKey(bytes: string) {
    const ws = wsRef.current
    if (claimed && ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify({ t: 'keys', text: bytes }))
    }
  }

  return (
    // `Section`, not a hand-rolled eyebrow row: on Task.tsx this block sits
    // between two real Sections (History above, the queue below), so a private
    // copy of their header markup is the one of the three that can drift.
    //
    // `boxed={false}` because the children below are already drawn - the key
    // bar and the black pane are their own objects, and a PanelCard around them
    // would nest two containers at the same rung of the elevation ladder.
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
              <Button size="sm" variant="outline" onClick={release}>Release keyboard</Button>
            </>
          ) : (
            <>
              {/* Naming the reason, because the keystrokes this tab sent after
                  losing the claim went nowhere: "read only" alone reads as a
                  state it chose. */}
              <span className={taken ? toneText.warn : 'text-muted-foreground'}>
                {taken ? 'another viewer took the keyboard' : 'read only'}
              </span>
              <Button size="sm" variant="outline" disabled={phase !== 'open'} onClick={claim}>
                Claim keyboard
              </Button>
            </>
          )}
        </div>
      }
    >
      {/* A blank black rectangle looks identical whether the run is quiet or
          the socket is gone - this is the one place that difference is on
          screen at all, so it stays visible even while claimed. The two are
          drawn apart on purpose: connecting is a wait and is announced
          politely, a dead socket is a refusal and interrupts. */}
      {phase === 'connecting' && <Loading level="block" what="connecting" />}
      {phase === 'disconnected' && (
        <Notice tone="bad">disconnected - the run keeps going, this window does not</Notice>
      )}
      {claimed && <TerminalKeys onKey={sendKey} />}
      {/* Still black - a terminal is black - but a rung of the elevation ladder
          rather than the only filled block on the screen. */}
      <div ref={containerRef} className="h-64 rounded-md border border-border bg-black p-1" />
    </Section>
  )
}

interface InFrame {
  t: string
  b64?: unknown
  writer?: unknown
  taken?: unknown
}

function parseFrame(raw: unknown): InFrame | null {
  if (typeof raw !== 'string') return null
  try {
    const obj: unknown = JSON.parse(raw)
    return obj && typeof obj === 'object' && typeof (obj as InFrame).t === 'string'
      ? (obj as InFrame)
      : null
  } catch {
    return null
  }
}

/** Raw bytes, not a JS string of them: the daemon's pane bytes can be any
 *  encoding a build or a test happened to print, and `atob` alone would hand
 *  xterm a string where each character is one byte rather than one codepoint.
 *  `term.write` takes a `Uint8Array` and runs its own UTF-8 decoder over it -
 *  the same decode a real terminal does - so multi-byte output round-trips
 *  instead of coming out as mojibake. */
function decodeBytes(b64: string): Uint8Array {
  const binary = atob(b64)
  const bytes = new Uint8Array(binary.length)
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i)
  return bytes
}
