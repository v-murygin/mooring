import { StrictMode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'

import type { SessionDetail } from '@/api/sessions'
import { ControlStrip } from '@/components/ControlStrip'
import { openSessionSocket } from '@/lib/sessionSocket'

class FakeWebSocket {
  static instances: FakeWebSocket[] = []
  static readonly OPEN = 1
  static readonly CLOSED = 3
  readyState = 0
  sent: unknown[] = []
  onopen: (() => void) | null = null
  onclose: (() => void) | null = null
  onerror: (() => void) | null = null
  onmessage: ((ev: { data: string }) => void) | null = null
  constructor(readonly url: string) { FakeWebSocket.instances.push(this) }
  send(data: string) { this.sent.push(JSON.parse(data)) }
  close() { this.readyState = 3; this.onclose?.() }
  open() { this.readyState = 1; this.onopen?.() }
  push(frame: unknown) { act(() => this.onmessage?.({ data: JSON.stringify(frame) })) }
}

/** The upload's XHR, answered by the test. */
class FakeXHR {
  static all: FakeXHR[] = []
  method = ''
  url = ''
  headers: Record<string, string> = {}
  body: Blob | null = null
  status = 0
  responseText = ''
  withCredentials = false
  upload: { onprogress: ((e: { lengthComputable: boolean; loaded: number; total: number }) => void) | null } = { onprogress: null }
  onload: (() => void) | null = null
  onerror: (() => void) | null = null
  onabort: (() => void) | null = null
  open(method: string, url: string) { this.method = method; this.url = url }
  setRequestHeader(name: string, value: string) { this.headers[name] = value }
  send(body: Blob) { this.body = body; FakeXHR.all.push(this) }
  progress(loaded: number, total: number) { act(() => this.upload.onprogress?.({ lengthComputable: true, loaded, total })) }
  respond(status: number, body: unknown) {
    this.status = status
    this.responseText = JSON.stringify(body)
    act(() => this.onload?.())
  }
  fail() { act(() => this.onerror?.()) }
}

let nextId = 500

function detail(id: number, over: Partial<SessionDetail['session']> = {}): SessionDetail {
  return {
    session: {
      id, machine_id: 2, machine_name: 'studio', online: true, account: 1, origin: 'platform',
      title: 'Fix it', cwd: '/Users/me/app', model: 'opus', effort: 'high', permission_mode: 'auto',
      state: 'idle', display_state: 'idle', needs_input_kind: null, markers: [],
      generation: 3, meta: {}, created_at: '2026-11-20T10:00:00Z', last_activity_at: null,
      ended_at: null, end_reason: null, tmux_name: `cs-${id}`, report: null, report_status: null,
      report_attachments: null, ...over,
    },
    events: [],
    answer: { buttons: [], reason: null },
  }
}

let bitmap = { width: 3000, height: 1500 }
const drawn: Array<{ width: number; height: number }> = []

beforeEach(() => {
  vi.stubGlobal('WebSocket', FakeWebSocket)
  vi.stubGlobal('XMLHttpRequest', FakeXHR)
  Object.assign(URL, { createObjectURL: vi.fn(() => 'blob:preview'), revokeObjectURL: vi.fn() })
  drawn.length = 0
  vi.stubGlobal('createImageBitmap', vi.fn(async (f: File) => {
    if (/heic/i.test(f.type)) throw new Error('cannot decode')
    return { ...bitmap, close: () => {} }
  }))
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation(function (this: HTMLCanvasElement) {
    return {
      drawImage: () => drawn.push({ width: this.width, height: this.height }),
      getImageData: () => ({ data: new Uint8ClampedArray([0, 0, 0, 255]) }),
      fillRect: () => {},
    } as unknown as CanvasRenderingContext2D
  } as never)
  vi.spyOn(HTMLCanvasElement.prototype, 'toBlob').mockImplementation((cb, type) => {
    cb(new Blob([new Uint8Array(300)], { type: type ?? 'image/png' }))
  })
})
afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  FakeWebSocket.instances = []
  FakeXHR.all = []
})

function setup({ features = true, over = {} as Partial<SessionDetail['session']>, strict = false, id = nextId++ } = {}) {
  const socket = openSessionSocket(String(id), { terminal: true, chat: false })
  const ws = FakeWebSocket.instances.at(-1)!
  ws.open()
  const strip = <ControlStrip socket={socket} detail={detail(id, over)} onAnswered={() => {}} features={features} />
  render(strict ? <StrictMode>{strip}</StrictMode> : strip)
  ws.push({ t: 'claim', writer: true })
  const box = screen.getByLabelText('Message') as HTMLTextAreaElement
  return { id, ws, box }
}

const pick = (...files: File[]) =>
  fireEvent.change(screen.getByTestId('attach-input'), { target: { files } })
const text = (name: string, size = 20, type = 'text/plain') => new File([new Uint8Array(size)], name, { type })
const PATH = '/state/attachments/cs-1/3f9a1c2e-notes.txt'

async function upload(n = 1): Promise<FakeXHR> {
  await waitFor(() => expect(FakeXHR.all).toHaveLength(n))
  return FakeXHR.all[n - 1]
}

describe('ComposerAttachments', () => {
  it('picking a file uploads it and inserts the returned path', async () => {
    const { id, box } = setup()
    expect(screen.getByTestId('attach-input')).toHaveAttribute('accept', 'image/*,.pdf,.txt,.md,.log,.json,.csv,.yaml,.yml,.diff,.patch')
    expect(screen.getByTestId('attach-input')).toHaveAttribute('multiple')
    fireEvent.change(box, { target: { value: 'look at' } })
    pick(text('notes.txt'))
    const xhr = await upload()
    expect(xhr.method).toBe('POST')
    expect(xhr.url).toBe(`/_api/sessions/${id}/attachments`)
    expect(xhr.headers['X-WM-Filename']).toBe('notes.txt')
    expect(xhr.headers['Content-Type']).toBe('text/plain')
    const chips = screen.getByRole('list', { name: 'Attachments' })
    expect(within(chips).getByText('notes.txt')).toBeInTheDocument()
    xhr.progress(5, 10)
    expect(within(chips).getByRole('progressbar', { name: 'Uploading notes.txt' })).toHaveAttribute('aria-valuenow', '50')
    expect(within(chips).getByText('Uploading 50%')).toBeInTheDocument()
    xhr.respond(201, { path: PATH, name: 'notes.txt', size: 20 })
    await waitFor(() => expect(box).toHaveValue(`look at ${PATH} `))
    expect(within(chips).getByText('Attached')).toBeInTheDocument()
    expect(within(chips).queryByRole('progressbar')).toBeNull()
  })

  it('a 3000 px image is downscaled to 2000 before it goes', async () => {
    setup()
    bitmap = { width: 3000, height: 1500 }
    pick(new File([new Uint8Array(4000)], 'shot.jpg', { type: 'image/jpeg' }))
    const xhr = await upload()
    expect(drawn).toEqual([{ width: 2000, height: 1000 }])
    expect(xhr.body?.type).toBe('image/jpeg')
    expect(xhr.body?.size).toBe(300)
    expect(xhr.headers['X-WM-Filename']).toBe('shot.jpg')
    // The chip shows a thumbnail of what goes up.
    expect(screen.getByRole('list', { name: 'Attachments' }).querySelector('img')).toHaveAttribute('src', 'blob:preview')
  })

  it('a re-encoded image takes its new extension; a HEIC the browser cannot read is refused', async () => {
    setup()
    bitmap = { width: 800, height: 600 }
    pick(new File([new Uint8Array(10)], 'scan.bmp', { type: 'image/bmp' }))
    const xhr = await upload()
    expect(xhr.headers['X-WM-Filename']).toBe('scan.jpg')
    pick(new File([new Uint8Array(10)], 'IMG_0001.HEIC', { type: 'image/heic' }))
    expect(await screen.findByText('HEIC is not supported - pick Most Compatible or a screenshot')).toBeInTheDocument()
    expect(FakeXHR.all).toHaveLength(1)
    expect(screen.queryByRole('button', { name: 'Retry IMG_0001.HEIC' })).toBeNull()
  })

  it('remove deletes the path text', async () => {
    const { box } = setup()
    pick(text('notes.txt'))
    ;(await upload()).respond(201, { path: PATH, name: 'notes.txt', size: 20 })
    await waitFor(() => expect(box).toHaveValue(`${PATH} `))
    fireEvent.change(box, { target: { value: `see ${PATH} and fix it` } })
    fireEvent.click(screen.getByRole('button', { name: 'Remove notes.txt' }))
    expect(box).toHaveValue('see and fix it')
    expect(screen.queryByRole('list', { name: 'Attachments' })).toBeNull()
  })

  it('offline shows Mac offline, and Retry sends it again', async () => {
    const { box } = setup()
    pick(text('notes.txt'))
    ;(await upload()).respond(503, { detail: 'machine offline' })
    expect(await screen.findByText('Mac offline')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Retry notes.txt' }))
    const again = await upload(2)
    expect(again.headers['X-WM-Filename']).toBe('notes.txt')
    again.respond(201, { path: PATH, name: 'notes.txt', size: 20 })
    await waitFor(() => expect(box).toHaveValue(`${PATH} `))
    expect(screen.queryByText('Mac offline')).toBeNull()
  })

  it('a request that never reached the panel is a connection failure, not a refusal', async () => {
    setup()
    pick(text('notes.txt'))
    ;(await upload()).fail()
    expect(await screen.findByText('Upload failed - check the connection')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Retry notes.txt' })).toBeInTheDocument()
  })

  it('words each refusal as its chip says it', async () => {
    setup()
    const cases: Array<[number, string, string, boolean]> = [
      [413, 'file too large', 'Too large', false],
      [415, 'unsupported file type', 'Not this kind of file', false],
      [409, 'bad_name', 'Not this kind of file', false],
      [409, 'quota', 'Too large', false],
      [504, 'machine did not answer', 'Upload failed - try again', true],
      [400, 'X-WM-Filename must name the file', 'Not this kind of file', false],
      [409, 'not_mapped', 'This session cannot take attachments', false],
      [409, 'this session cannot take attachments', 'This session cannot take attachments', false],
      [409, 'io', 'Upload failed - try again', true],
    ]
    for (const [i, [status, reason, words, retry]] of cases.entries()) {
      pick(text(`f${i}.txt`))
      ;(await upload(i + 1)).respond(status, { detail: reason })
      const chip = (await screen.findByText(`f${i}.txt`)).closest('li')!
      await waitFor(() => expect(chip).toHaveTextContent(words))
      expect(within(chip).queryByRole('button', { name: `Retry f${i}.txt` }) !== null).toBe(retry)
    }
  })

  it('too large or of a kind the agent refuses is never sent', async () => {
    setup()
    pick(text('huge.log', 10 * 1024 * 1024 + 1), text('tool.py', 10, 'text/x-python'))
    expect(await screen.findByText('Too large')).toBeInTheDocument()
    expect(await screen.findByText('Not this kind of file')).toBeInTheDocument()
    // A known type without an allowlisted extension is named by its type.
    pick(text('README', 10, 'text/markdown'))
    expect((await upload()).headers['X-WM-Filename']).toBe('README.md')
  })

  it('at most 10 files go with one message', async () => {
    setup()
    pick(...Array.from({ length: 11 }, (_, i) => text(`f${i}.txt`)))
    expect(await screen.findByText('At most 10 files go with one message')).toBeInTheDocument()
    expect(within(screen.getByRole('list', { name: 'Attachments' })).getAllByRole('listitem')).toHaveLength(10)
  })

  it('a pasted image is named for the moment it was pasted', async () => {
    const { box } = setup()
    vi.spyOn(Date, 'now').mockReturnValue(1763750000000)
    bitmap = { width: 400, height: 300 }
    const paste = new Event('paste', { bubbles: true, cancelable: true })
    Object.defineProperty(paste, 'clipboardData', {
      value: { types: ['Files'], files: [new File([new Uint8Array(10)], 'image.png', { type: 'image/png' })] },
    })
    act(() => { box.dispatchEvent(paste) })
    expect(paste.defaultPrevented).toBe(true)
    expect((await upload()).headers['X-WM-Filename']).toBe('paste-1763750000000.png')
    // Plain text pastes as text.
    const words = new Event('paste', { bubbles: true, cancelable: true })
    Object.defineProperty(words, 'clipboardData', { value: { types: ['text/plain'], files: [] } })
    box.dispatchEvent(words)
    expect(words.defaultPrevented).toBe(false)
  })

  it('a file dropped on the composer goes the same way', async () => {
    const { box } = setup()
    const drop = new Event('drop', { bubbles: true, cancelable: true })
    Object.defineProperty(drop, 'dataTransfer', { value: { files: [text('log.txt')], types: ['Files'] } })
    act(() => { box.parentElement!.dispatchEvent(drop) })
    expect(drop.defaultPrevented).toBe(true)
    expect((await upload()).headers['X-WM-Filename']).toBe('log.txt')
  })

  it('after a sent message the chips whose paths went with it leave', async () => {
    const { ws, box } = setup()
    pick(text('notes.txt'))
    ;(await upload()).respond(201, { path: PATH, name: 'notes.txt', size: 20 })
    await waitFor(() => expect(box).toHaveValue(`${PATH} `))
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    const frame = ws.sent.find((f) => (f as { t: string }).t === 'keys') as { ack: string; text: string }
    expect(frame.text).toBe(`${PATH} `)
    ws.push({ t: 'ack', ack: frame.ack, ok: true })
    await waitFor(() => expect(screen.queryByRole('list', { name: 'Attachments' })).toBeNull())
  })

  it('Attach is there only for an agent 0.4.0+, and off while the Mac is offline', () => {
    setup({ features: false })
    expect(screen.queryByRole('button', { name: 'Attach' })).toBeNull()
    cleanup()
    FakeWebSocket.instances = []
    const { ws } = setup()
    expect(screen.getByRole('button', { name: 'Attach' })).toBeEnabled()
    ws.push({ t: 'agent', online: false })
    expect(screen.getByRole('button', { name: 'Attach' })).toBeDisabled()
  })

  it('an upload that lands while text is selected keeps the selected text', async () => {
    const { box } = setup()
    fireEvent.change(box, { target: { value: 'a long message I typed' } })
    pick(text('notes.txt'))
    const xhr = await upload()
    // Select all, as for a copy, while the upload is on its way.
    box.setSelectionRange(0, box.value.length)
    xhr.respond(201, { path: PATH, name: 'notes.txt', size: 20 })
    await waitFor(() => expect(box).toHaveValue(`a long message I typed ${PATH} `))
    // Mid-text, the selection collapses to its end and the path goes there.
    pick(text('b.txt'))
    const second = await upload(2)
    box.setSelectionRange(2, 6)
    second.respond(201, { path: '/p/b.txt', name: 'b.txt', size: 20 })
    await waitFor(() => expect(box).toHaveValue(`a long /p/b.txt message I typed ${PATH} `))
  })

  it('a long name is shortened to what the agent keeps, its extension kept', async () => {
    setup()
    pick(text(`${'я'.repeat(140)}.txt`))
    const name = decodeURIComponent((await upload()).headers['X-WM-Filename'])
    expect(name.length).toBe(80)
    expect(name.endsWith('.txt')).toBe(true)
  })

  it('a sent message takes only the chips whose paths went with it', async () => {
    const { ws, box } = setup()
    pick(text('a.txt'))
    ;(await upload()).respond(201, { path: '/p/a.txt', name: 'a.txt', size: 20 })
    await waitFor(() => expect(box).toHaveValue('/p/a.txt '))
    pick(text('b.txt'))
    ;(await upload(2)).respond(201, { path: '/p/b.txt', name: 'b.txt', size: 20 })
    await waitFor(() => expect(box).toHaveValue('/p/a.txt /p/b.txt '))
    // The owner deletes b's path and sends the rest.
    fireEvent.change(box, { target: { value: 'look at /p/a.txt' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    const frame = ws.sent.find((f) => (f as { t: string }).t === 'keys') as { ack: string }
    ws.push({ t: 'ack', ack: frame.ack, ok: true })
    await waitFor(() => expect(screen.queryByText('a.txt')).toBeNull())
    expect(screen.getByText('b.txt')).toBeInTheDocument()
  })

  it('a landed path waiting for the composer is inserted once, even under StrictMode', async () => {
    const { id } = setup()
    pick(text('notes.txt'))
    const xhr = await upload()
    // The owner leaves the session while it goes; it lands with no composer on screen.
    cleanup()
    xhr.respond(201, { path: PATH, name: 'notes.txt', size: 20 })
    // Back: a fresh composer (StrictMode runs its effects twice on mount).
    const { box } = setup({ id, strict: true })
    await waitFor(() => expect(box).toHaveValue(`${PATH} `))
    await new Promise((r) => setTimeout(r, 20))
    expect(box).toHaveValue(`${PATH} `)
  })

  it('a paste that carries text goes in as text, even with an image beside it', async () => {
    const { box } = setup()
    const paste = new Event('paste', { bubbles: true, cancelable: true })
    Object.defineProperty(paste, 'clipboardData', {
      value: {
        types: ['text/plain', 'text/html', 'Files'],
        files: [new File([new Uint8Array(10)], 'image.png', { type: 'image/png' })],
        getData: (type: string) => (type === 'text/plain' ? 'Q3 total\t1200' : ''),
      },
    })
    box.dispatchEvent(paste)
    expect(paste.defaultPrevented).toBe(false)
    await new Promise((r) => setTimeout(r, 20))
    expect(FakeXHR.all).toHaveLength(0)
  })

  it('a file copied in Finder pastes as the file, though its name rides along as text', async () => {
    const { box } = setup()
    vi.spyOn(Date, 'now').mockReturnValue(1763750000000)
    bitmap = { width: 400, height: 300 }
    const paste = new Event('paste', { bubbles: true, cancelable: true })
    Object.defineProperty(paste, 'clipboardData', {
      value: {
        types: ['text/plain', 'Files'],
        files: [new File([new Uint8Array(10)], 'Screenshot 2026-11-21.png', { type: 'image/png' })],
        getData: (type: string) => (type === 'text/plain' ? 'Screenshot 2026-11-21.png\n' : ''),
      },
    })
    act(() => { box.dispatchEvent(paste) })
    expect(paste.defaultPrevented).toBe(true)
    expect((await upload()).headers['X-WM-Filename']).toBe('paste-1763750000000.png')
  })

  it('a session gone from screen for an hour drops its chips and their previews', async () => {
    const now = vi.spyOn(Date, 'now')
    const t0 = 1763750000000
    now.mockReturnValue(t0)
    const { id } = setup()
    bitmap = { width: 400, height: 300 }
    pick(new File([new Uint8Array(10)], 'shot.png', { type: 'image/png' }))
    ;(await upload()).respond(503, { detail: 'machine offline' })
    await screen.findByText('Mac offline')
    cleanup()
    // Back within the hour: the chip is still there.
    now.mockReturnValue(t0 + 30 * 60_000)
    setup({ id })
    expect(screen.getByText('Mac offline')).toBeInTheDocument()
    cleanup()
    // An hour after it left, the next composer anywhere drops it.
    now.mockReturnValue(t0 + 30 * 60_000 + 61 * 60_000)
    setup()
    expect(URL.revokeObjectURL).toHaveBeenCalledWith('blob:preview')
    cleanup()
    setup({ id })
    expect(screen.queryByText('Mac offline')).toBeNull()
    // Gone from the store too: the next file there comes alone.
    pick(text('next.txt'))
    await upload(2)
    expect(within(screen.getByRole('list', { name: 'Attachments' })).getAllByRole('listitem')).toHaveLength(1)
    expect(screen.getByText('next.txt')).toBeInTheDocument()
  })

  it('a path that landed while away is never pruned before it reaches the box', async () => {
    const now = vi.spyOn(Date, 'now')
    const t0 = 1763750000000
    now.mockReturnValue(t0)
    const { id } = setup()
    pick(text('notes.txt'))
    const xhr = await upload()
    // The owner leaves before it lands; it lands with no composer on screen.
    cleanup()
    xhr.respond(201, { path: PATH, name: 'notes.txt', size: 20 })
    // Its answer is read a tick later.
    await act(async () => {})
    now.mockReturnValue(t0 + 61 * 60_000)
    setup()
    cleanup()
    const { box } = setup({ id })
    await waitFor(() => expect(box).toHaveValue(`${PATH} `))
    expect(screen.getByText('notes.txt')).toBeInTheDocument()
  })
})
