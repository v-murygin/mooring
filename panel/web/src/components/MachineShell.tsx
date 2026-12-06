import { useEffect, useRef } from 'react'
import { Terminal as XTerm, type ITheme } from '@xterm/xterm'
import { FitAddon } from '@xterm/addon-fit'
import '@xterm/xterm/css/xterm.css'

import { openShell, type ShellSocket, type ShellState } from '@/lib/shellSocket'

const FONT = '"JetBrains Mono Variable", ui-monospace, Menlo, monospace'

/** The terminal's colours, the same in both themes: a terminal is dark, and a light one would
 *  re-colour every ANSI sequence. The background is `--terminal` (#0B0B0C), so the frame's
 *  padding and xterm's own canvas are one colour; the cursor is the dark theme's focus blue.
 *  The ANSI colours are iOS's dark system colours, the brights their increased-contrast
 *  variants. Bright black is what dim and secondary text is drawn in, so it is iOS's system
 *  grey (6.0:1 here), not a shade a little above black. */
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

/** One Mac's shell, live. Mounting opens the shell with the fitted size; unmounting detaches,
 *  which leaves the Mac's shell its grace. The component owns one socket for its whole life:
 *  a new open is a new mount (the page changes the `key`). `onSocket` hands the page the
 *  socket (for Close and the key row), `onState` every state it reports, `onError` every frame
 *  the panel refused. The terminal keeps
 *  its buffer only while mounted. */
export function MachineShell({ machineId, onSocket, onState, onError }: {
  machineId: number
  onSocket?: (socket: ShellSocket) => void
  onState?: (state: ShellState) => void
  onError?: (reason: string) => void
}) {
  const containerRef = useRef<HTMLDivElement | null>(null)
  // The page's callbacks change on every render; the socket must not follow them.
  const handlers = useRef({ onSocket, onState, onError })
  handlers.current = { onSocket, onState, onError }

  useEffect(() => {
    const phone = window.matchMedia('(max-width: 767px)').matches
    const term = new XTerm({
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
    let disposed = false

    const onWindowResize = () => fit.fit()
    window.addEventListener('resize', onWindowResize)

    // The terminal fills whatever the page gives it, so its size changes without the window's:
    // the phone keyboard opens, the key row appears. One fit per frame at most.
    let frame = 0
    const observer = typeof ResizeObserver === 'undefined' || !container
      ? null
      : new ResizeObserver(() => {
        cancelAnimationFrame(frame)
        frame = requestAnimationFrame(() => fit.fit())
      })
    if (container) observer?.observe(container)

    // xterm measures its cell once, when it opens - with the fallback face if the webfont has
    // not arrived, which leaves every column a little off. So ask for the face (a canvas
    // measurement does not trigger a font load), and once the document's fonts are in, measure
    // again and fit. Setting the family to another value and back is what makes xterm
    // re-measure: setting it to the value it already has is a no-op. jsdom has no
    // `document.fonts`.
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

    const socket = openShell(machineId, { cols: term.cols, rows: term.rows })
    handlers.current.onSocket?.(socket)
    const offState = socket.onState((state) => handlers.current.onState?.(state))
    const offError = socket.onError((reason) => handlers.current.onError?.(reason))
    const offOutput = socket.onOutput((bytes) => term.write(bytes))
    const dataSub = term.onData((text) => { socket.send(text) })
    const resizeSub = term.onResize(({ cols, rows }) => { socket.resize(cols, rows) })

    return () => {
      disposed = true
      observer?.disconnect()
      cancelAnimationFrame(frame)
      window.removeEventListener('resize', onWindowResize)
      offState()
      offError()
      offOutput()
      dataSub.dispose()
      resizeSub.dispose()
      socket.detach()
      term.dispose()
    }
  }, [machineId])

  // Dark in both themes, edge to edge: no border, the near-black is the frame. The container
  // is laid over the frame's padding box, because a percentage height inside a box sized only
  // by `min-height` resolves to nothing.
  return (
    <div className="relative min-h-40 flex-1 rounded-lg bg-terminal">
      <div ref={containerRef} className="absolute inset-2" aria-label="Terminal" />
    </div>
  )
}
