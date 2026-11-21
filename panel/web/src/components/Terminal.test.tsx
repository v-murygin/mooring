import { afterEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

import { FitAddon } from '@xterm/addon-fit'

import { openSessionSocket, type SessionSocket } from '@/lib/sessionSocket'
import { Terminal } from './Terminal'

// A stand-in for the browser's WebSocket under a real `SessionSocket`, narrow
// enough to cover what `lib/sessionSocket.ts` does with one: open/close/error
// callbacks, `send`, and `readyState` compared against the class's own OPEN
// constant (the socket reads `WebSocket.OPEN`, not an instance property, so the
// mock must carry it too). The claim gate lives in the SessionSocket, so the
// real one is driven here: a hand-written fake of it would test the fake.
// Real network behaviour - handshakes, binary frames - is the relay's own test
// (panel/tests/test_relay.py), not this one; here the only question is what
// Terminal does with a socket that opens versus one that never does.
class MockSocket {
  static instances: MockSocket[] = []
  static nextFails = false
  static readonly CONNECTING = 0
  static readonly OPEN = 1
  static readonly CLOSING = 2
  static readonly CLOSED = 3

  readyState = MockSocket.CONNECTING
  sent: string[] = []
  onopen: (() => void) | null = null
  onclose: (() => void) | null = null
  onerror: (() => void) | null = null
  onmessage: ((ev: { data: string }) => void) | null = null

  constructor(readonly url: string) {
    MockSocket.instances.push(this)
    const fails = MockSocket.nextFails
    MockSocket.nextFails = false
    // Async, like a real handshake: Terminal must be correct for the tick
    // between mount and connect, not only for the end state.
    queueMicrotask(() => {
      if (fails) {
        this.readyState = MockSocket.CLOSED
        this.onerror?.()
        this.onclose?.()
      } else {
        this.readyState = MockSocket.OPEN
        this.onopen?.()
      }
    })
  }

  send(data: string) {
    this.sent.push(data)
  }

  close() {
    this.readyState = MockSocket.CLOSED
    this.onclose?.()
  }

  // Test-only: hand the component a frame as if the relay had sent it.
  serverSends(frame: unknown) {
    act(() => this.onmessage?.({ data: JSON.stringify(frame) }))
  }
}

let sockets: SessionSocket[] = []

function renderTerminal() {
  const socket = openSessionSocket('42', { terminal: true, chat: false })
  sockets.push(socket)
  return render(<Terminal socket={socket} />)
}

vi.stubGlobal('WebSocket', MockSocket)

afterEach(() => {
  cleanup()
  for (const socket of sockets) socket.close()
  sockets = []
  MockSocket.instances = []
  MockSocket.nextFails = false
})

describe('Terminal', () => {
  it('renders read-only until the keyboard is claimed', async () => {
    renderTerminal()
    expect(await screen.findByText(/read only/i)).toBeInTheDocument()
    expect(screen.queryByText(/you have the keyboard/i)).not.toBeInTheDocument()
  })

  it('says so when the socket is down instead of looking idle', async () => {
    // A blank black rectangle is indistinguishable from a quiet session - the
    // whole point of this component is that a viewer never has to guess which
    // one they are looking at.
    MockSocket.nextFails = true
    renderTerminal()
    expect(await screen.findByText(/disconnected/i)).toBeInTheDocument()
  })

  it('claims the keyboard on request and reflects the relay handing it back', async () => {
    renderTerminal()
    await screen.findByText(/read only/i)
    const socket = MockSocket.instances[0]

    fireEvent.click(screen.getByRole('button', { name: /claim keyboard/i }))
    expect(socket.sent).toContain(JSON.stringify({ t: 'claim' }))

    socket.serverSends({ t: 'claim', writer: true })
    expect(await screen.findByText(/you have the keyboard/i)).toBeInTheDocument()

    // A second tab, or the panel's own idle lapse, can hand the claim back
    // without this tab asking for it - the frame is the only truth here.
    socket.serverSends({ t: 'claim', writer: false })
    expect(await screen.findByText(/read only/i)).toBeInTheDocument()
  })

  it('says the keyboard was taken rather than looking like a choice', async () => {
    // The displaced tab was showing "you have the keyboard" while every
    // keystroke it sent was being dropped by the relay. "read only" alone
    // reads as a state this tab chose, so the frame carries `taken` and this
    // is where it lands.
    renderTerminal()
    await screen.findByText(/read only/i)
    const socket = MockSocket.instances[0]

    socket.serverSends({ t: 'claim', writer: true })
    await screen.findByText(/you have the keyboard/i)

    socket.serverSends({ t: 'claim', writer: false, taken: true })
    expect(await screen.findByText(/another viewer took the keyboard/i)).toBeInTheDocument()

    // And a claim granted afterwards clears it: the frame is the only truth,
    // in both directions.
    socket.serverSends({ t: 'claim', writer: true })
    expect(await screen.findByText(/you have the keyboard/i)).toBeInTheDocument()
  })

  it('never sends a key frame before the claim is granted', async () => {
    // Paste drives the exact path a real keystroke does - xterm's own paste
    // handler calls `coreService.triggerDataEvent`, the same call a typed
    // character reaches via keydown/keypress - so this is real input into the
    // terminal, not a call into Terminal.tsx's internals. The claimed half at
    // the end is what makes the first assertion mean something: if paste were
    // silently inert in this environment, both halves would pass for the same
    // wrong reason, exactly the vacuous shape this test used to have.
    const { container } = renderTerminal()
    await screen.findByText(/read only/i)
    const socket = MockSocket.instances[0]
    // The socket must actually be OPEN before the first paste, not merely
    // constructed: Terminal.tsx also gates on `ws.readyState`, and without
    // this wait a paste that arrives during 'connecting' would send nothing
    // for THAT reason, leaving the claim guard unexercised either way.
    await waitFor(() => expect(socket.readyState).toBe(MockSocket.OPEN))
    const xterm = container.querySelector('.xterm')
    if (!xterm) throw new Error('xterm did not mount')

    pasteInto(xterm, 'ls\r')
    expect(socket.sent.some((f) => JSON.parse(f).t === 'keys')).toBe(false)

    fireEvent.click(screen.getByRole('button', { name: /claim keyboard/i }))
    socket.serverSends({ t: 'claim', writer: true })
    await screen.findByText(/you have the keyboard/i)

    pasteInto(xterm, 'ls\r')
    expect(socket.sent).toContainEqual(JSON.stringify({ t: 'keys', text: 'ls\r' }))
  })

  it('shows no key bar of its own', async () => {
    // The key bar is the ControlStrip's, under every tab: one per page.
    renderTerminal()
    await screen.findByText(/read only/i)
    MockSocket.instances[0].serverSends({ t: 'claim', writer: true })
    await screen.findByText(/you have the keyboard/i)
    expect(screen.queryByRole('button', { name: /^ctrl-c$/i })).toBeNull()
  })

  it('fits after fonts are ready', async () => {
    // xterm measures its cell when it opens, with whatever face is loaded by
    // then; the fit that counts is the one after the webfont arrived. jsdom
    // has no `document.fonts`, so one is stubbed with a `ready` the test
    // resolves by hand.
    let fontsReady!: () => void
    const ready = new Promise<void>((resolve) => { fontsReady = resolve })
    Object.defineProperty(document, 'fonts', { value: { ready }, configurable: true })
    const fit = vi.spyOn(FitAddon.prototype, 'fit')
    try {
      renderTerminal()
      await screen.findByText(/read only/i)
      const before = fit.mock.calls.length
      expect(before).toBeGreaterThan(0)
      await act(async () => { fontsReady(); await ready })
      await waitFor(() => expect(fit.mock.calls.length).toBe(before + 1))
    } finally {
      fit.mockRestore()
      Reflect.deleteProperty(document, 'fonts')
    }
  })

  it('sends nothing when the socket has closed under a held claim', async () => {
    const { container } = renderTerminal()
    await screen.findByText(/read only/i)
    const socket = MockSocket.instances[0]
    await waitFor(() => expect(socket.readyState).toBe(MockSocket.OPEN))
    socket.serverSends({ t: 'claim', writer: true })
    await screen.findByText(/you have the keyboard/i)
    const xterm = container.querySelector('.xterm')
    if (!xterm) throw new Error('xterm did not mount')
    const before = socket.sent.length
    socket.readyState = MockSocket.CLOSED
    pasteInto(xterm, 'ls\r')
    expect(socket.sent.length).toBe(before)
  })
})

/** Feeds text into an xterm.js DOM tree the way a real paste does: a `paste`
 *  event carrying `clipboardData`, which is exactly what xterm's own handler
 *  reads via `clipboardData.getData` - registered on both the helper textarea
 *  and the `.xterm` container. A plain `Event`, not `new ClipboardEvent`:
 *  jsdom in this project's test environment does not implement the
 *  ClipboardEvent constructor, and xterm's handler only ever reads the one
 *  property this stubs in. Chosen over simulating keydown/keypress because
 *  xterm derives a typed character's data from browser-specific
 *  keyCode/charCode fields a synthetic KeyboardEvent cannot reproduce
 *  reliably in jsdom - paste is the one input path xterm resolves from
 *  `data` alone. */
function pasteInto(el: Element, text: string) {
  const event = new Event('paste', { bubbles: true, cancelable: true })
  Object.defineProperty(event, 'clipboardData', { value: { getData: () => text } })
  el.dispatchEvent(event)
}
