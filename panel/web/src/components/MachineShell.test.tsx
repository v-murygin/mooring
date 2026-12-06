import { afterEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, render, waitFor } from '@testing-library/react'

import { FitAddon } from '@xterm/addon-fit'

import type { ShellSocket, ShellState } from '@/lib/shellSocket'
import { MachineShell } from './MachineShell'

// A fake `ShellSocket`: what the component does with the socket is the question here, and the
// socket's own frames are `lib/shellSocket.test.ts`.
const fakes: Array<ShellSocket & {
  machineId: number
  size: { cols: number; rows: number }
  emitOutput: (bytes: Uint8Array) => void
  emitState: (s: ShellState) => void
  emitError: (reason: string) => void
}> = []

vi.mock('@/lib/shellSocket', () => ({
  openShell: (machineId: number, size: { cols: number; rows: number }) => {
    let output: ((b: Uint8Array) => void) | null = null
    let state: ((s: ShellState) => void) | null = null
    let error: ((reason: string) => void) | null = null
    const fake = {
      machineId,
      size,
      send: vi.fn(),
      resize: vi.fn(),
      close: vi.fn(),
      detach: vi.fn(),
      onOutput: (cb: (b: Uint8Array) => void) => { output = cb; return () => { output = null } },
      onState: (cb: (s: ShellState) => void) => { state = cb; cb({ phase: 'connecting' }); return () => { state = null } },
      onError: (cb: (reason: string) => void) => { error = cb; return () => { error = null } },
      emitError: (reason: string) => error?.(reason),
      emitOutput: (bytes: Uint8Array) => output?.(bytes),
      emitState: (s: ShellState) => state?.(s),
    }
    fakes.push(fake)
    return fake
  },
}))

afterEach(() => {
  cleanup()
  fakes.length = 0
})

/** Feeds text into xterm the way a real paste does: a plain `paste` Event with `clipboardData`
 *  (jsdom has no ClipboardEvent). Paste resolves from `data` alone and reaches `onData`, the
 *  same path a typed key takes. */
function pasteInto(el: Element, text: string) {
  const event = new Event('paste', { bubbles: true, cancelable: true })
  Object.defineProperty(event, 'clipboardData', { value: { getData: () => text } })
  el.dispatchEvent(event)
}

function xtermOf(container: HTMLElement) {
  const el = container.querySelector('.xterm')
  if (!el) throw new Error('xterm did not mount')
  return el
}

describe('MachineShell', () => {
  it('opens the shell of its machine on mount with the fitted size', () => {
    render(<MachineShell machineId={7} />)
    expect(fakes).toHaveLength(1)
    expect(fakes[0].machineId).toBe(7)
    // jsdom has no layout, so the fit leaves xterm's own 80x24.
    expect(fakes[0].size).toEqual({ cols: 80, rows: 24 })
  })

  it('hands the socket and every state to the page', () => {
    const onSocket = vi.fn()
    const onState = vi.fn()
    render(<MachineShell machineId={7} onSocket={onSocket} onState={onState} />)
    expect(onSocket).toHaveBeenCalledWith(fakes[0])
    expect(onState).toHaveBeenLastCalledWith({ phase: 'connecting' })
    act(() => fakes[0].emitState({ phase: 'open' }))
    expect(onState).toHaveBeenLastCalledWith({ phase: 'open' })
  })

  it('hands the page every frame the panel refused', () => {
    const onError = vi.fn()
    const { unmount } = render(<MachineShell machineId={7} onError={onError} />)
    act(() => fakes[0].emitError('too_long'))
    expect(onError).toHaveBeenCalledWith('too_long')
    unmount()
    act(() => fakes[0].emitError('bad_frame'))
    expect(onError).toHaveBeenCalledTimes(1)
  })

  it('what the owner types goes to send', () => {
    const { container } = render(<MachineShell machineId={7} />)
    pasteInto(xtermOf(container), 'ls\r')
    expect(fakes[0].send).toHaveBeenCalledWith('ls\r')
  })

  it('writes output to the terminal', async () => {
    const { container } = render(<MachineShell machineId={7} />)
    act(() => fakes[0].emitOutput(new TextEncoder().encode('hello from the mac')))
    await waitFor(() => expect(container.querySelector('.xterm-rows')?.textContent).toContain('hello from the mac'))
  })

  it("an xterm resize goes to resize with the terminal's new size", () => {
    // jsdom has no layout, so the size the fit would find is stubbed after the first fit.
    render(<MachineShell machineId={7} />)
    const fit = vi.spyOn(FitAddon.prototype, 'proposeDimensions').mockReturnValue({ cols: 120, rows: 40 })
    try {
      act(() => { window.dispatchEvent(new Event('resize')) })
      expect(fakes[0].resize).toHaveBeenCalledWith(120, 40)
    } finally {
      fit.mockRestore()
    }
  })

  it('unmounting detaches, and does not close', () => {
    const { unmount } = render(<MachineShell machineId={7} />)
    unmount()
    expect(fakes[0].detach).toHaveBeenCalledOnce()
    expect(fakes[0].close).not.toHaveBeenCalled()
  })

  it('fits again once the fonts are ready', async () => {
    // xterm measures its cell when it opens, with whatever face is loaded by then; the fit
    // that counts is the one after the webfont arrived. jsdom has no `document.fonts`.
    let fontsReady!: () => void
    const ready = new Promise<void>((resolve) => { fontsReady = resolve })
    Object.defineProperty(document, 'fonts', { value: { ready }, configurable: true })
    const fit = vi.spyOn(FitAddon.prototype, 'fit')
    try {
      render(<MachineShell machineId={7} />)
      const before = fit.mock.calls.length
      expect(before).toBeGreaterThan(0)
      await act(async () => { fontsReady(); await ready })
      await waitFor(() => expect(fit.mock.calls.length).toBe(before + 1))
    } finally {
      fit.mockRestore()
      Reflect.deleteProperty(document, 'fonts')
    }
  })
})
