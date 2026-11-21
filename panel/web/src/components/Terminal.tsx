import { useEffect, useId, useRef, useState } from 'react'
import { Terminal as XTerm, type ITheme } from '@xterm/xterm'
import { FitAddon } from '@xterm/addon-fit'
import '@xterm/xterm/css/xterm.css'

import { KeyboardClaim } from '@/components/ControlStrip'
import { Loading } from '@/components/Loading'
import { Notice } from '@/components/Notice'
import type { Connection, SessionSocket } from '@/lib/sessionSocket'

const FONT = '"JetBrains Mono Variable", ui-monospace, Menlo, monospace'

/** The terminal's colours (spec 6.6), the same in both themes: a terminal is
 *  dark, and a light one would re-colour every ANSI sequence. The background
 *  is `--terminal` (#0B0B0C), so the frame's padding and xterm's own canvas
 *  are one colour; the cursor is the dark theme's focus blue. The ANSI colours
 *  are iOS's dark system colours, the brights their increased-contrast
 *  variants. Bright black is what dim and secondary text is drawn in, so it is
 *  iOS's system grey (6.0:1 here), not a shade a little above black. */
const THEME: ITheme = {
  background: '#0B0B0C',
  foreground: '#E5E5EA',
  cursor: '#0A84FF',
  cursorAccent: '#0B0B0C',
  selectionBackground: '#0A84FF4D',
  black: '#2C2C2E',
  red: '#FF453A',
  green: '#30D158',
  yellow: '#FFD60A',
  blue: '#0A84FF',
  magenta: '#BF5AF2',
  cyan: '#64D2FF',
  white: '#D1D1D6',
  brightBlack: '#8E8E93',
  brightRed: '#FF6961',
  brightGreen: '#30DB5B',
  brightYellow: '#FFD426',
  brightBlue: '#409CFF',
  brightMagenta: '#DA8FFF',
  brightCyan: '#70D7FF',
  brightWhite: '#FFFFFF',
}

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
 *
 *  `claimStrip={false}` leaves the claim line out where the screen already
 *  shows the same control: the Session's dock carries it under both tabs, and
 *  two "Claim keyboard" buttons for one act read as two different claims.
 */
export function Terminal({ socket, claimStrip = true }: { socket: SessionSocket; claimStrip?: boolean }) {
  const headingId = useId()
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
    const phone = window.matchMedia('(max-width: 767px)').matches
    const term = new XTerm({
      convertEol: true,
      disableStdin: true,
      cursorBlink: true,
      fontFamily: FONT,
      fontSize: phone ? 12 : 13,
      lineHeight: 1.2,
      theme: THEME,
    })
    const fit = new FitAddon()
    term.loadAddon(fit)
    const container = containerRef.current
    if (container) term.open(container)
    fit.fit()
    termRef.current = term
    let disposed = false

    const onWindowResize = () => fit.fit()
    window.addEventListener('resize', onWindowResize)

    // The pane fills whatever the Session frame gives it, so its size changes
    // without the window's: a tab switch shows it (it was `display: none`), the
    // dock grows a line, the phone keyboard opens. One fit per frame at most.
    let frame = 0
    const observer = typeof ResizeObserver === 'undefined' || !container
      ? null
      : new ResizeObserver(() => {
        cancelAnimationFrame(frame)
        frame = requestAnimationFrame(() => fit.fit())
      })
    if (container) observer?.observe(container)

    // xterm measures its cell once, when it opens - with the fallback face if
    // the webfont has not arrived, which leaves every column a little off. So
    // ask for the face (a canvas measurement does not trigger a font load),
    // and once the document's fonts are in, measure again and fit. Setting the
    // family to another value and back is what makes xterm re-measure: setting
    // it to the value it already has is a no-op. jsdom has no `document.fonts`.
    const fonts = (document as Document & { fonts?: FontFaceSet }).fonts
    if (fonts?.ready) {
      void fonts.load?.(`${term.options.fontSize}px "JetBrains Mono Variable"`).catch(() => {})
      void fonts.ready.then(() => {
        if (disposed) return
        term.options.fontFamily = 'monospace'
        term.options.fontFamily = FONT
        fit.fit()
      })
    }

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
      disposed = true
      observer?.disconnect()
      cancelAnimationFrame(frame)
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
    // The pane fills its tab (spec 6.6): a column whose last child, the
    // frame, takes the height that is left. The heading is for a screen
    // reader - the tab above already says "Terminal" on screen.
    //
    // The key bar is not here: it lives in the screen's `ControlStrip`, under
    // every tab, so the page has exactly one.
    //
    // No outer margin: the screen that composes this owns the rhythm between
    // its blocks, and a component carrying its own would double up wherever
    // the parent already spaces its children.
    <section aria-labelledby={headingId} className="flex h-full min-h-0 flex-col gap-2">
      <h2 id={headingId} className="sr-only">Terminal</h2>
      {/* The claim status line, in the dock's words (KeyboardClaim). It names
          the reason when the claim was taken, because the keystrokes this tab
          sent after losing it went nowhere: "read only" alone reads as a state
          it chose. */}
      {claimStrip && (
        <KeyboardClaim
          writer={claimed}
          taken={taken}
          canClaim={phase === 'open'}
          onClaim={() => { void socket.claim() }}
          onRelease={() => socket.release()}
        />
      )}
      {/* A blank black rectangle looks identical whether the session is quiet or
          the socket is gone - this is the one place that difference is on
          screen at all, so it stays visible even while claimed. The two are
          drawn apart on purpose: connecting is a wait and is announced
          politely, a dead socket is a refusal and interrupts. */}
      {phase === 'connecting' && <Loading level="block" what="connecting" />}
      {phase === 'closed' && (
        <Notice tone="bad">disconnected - the session keeps going; this window is reconnecting</Notice>
      )}
      {/* Dark in both themes, edge to edge: no border, the near-black
          is the frame (spec 6.6). The frame takes the height that is left, with a
          floor so the pane never fits itself to nothing where its parent has
          no height to give; xterm's container is laid over the frame's
          padding box, because a percentage height inside a box sized only by
          `min-height` resolves to nothing. The container is never unmounted:
          xterm attached to it on mount. The phone floor is low on purpose:
          with a question and the composer up, the dock leaves the tab a few
          lines, and a taller floor would run the pane under the dock. */}
      <div className="relative min-h-20 flex-1 rounded-lg bg-terminal md:min-h-64">
        <div ref={containerRef} className="absolute inset-2" />
      </div>
    </section>
  )
}
