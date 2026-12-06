import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'

import { ForkAtContext } from '../forkAt'
import type { ChatItem } from '../items'
import { ConversationItemView } from './ConversationItemView'
import { BashVisualizer } from './tools/BashVisualizer'

let writeText: ReturnType<typeof vi.fn>
beforeEach(() => {
  writeText = vi.fn().mockResolvedValue(undefined)
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } })
})
afterEach(() => {
  cleanup()
  vi.useRealTimers()
})

const user: ChatItem = { id: 'u', kind: 'user', text: 'run the tests' }
const assistant: ChatItem = { id: 'a', kind: 'message', text: 'All green.\n\n```sh\nnpm test\n```' }

describe('copy affordances', () => {
  it('copies the owner message', async () => {
    render(<ConversationItemView item={user} />)
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Copy message' })) })
    expect(writeText).toHaveBeenCalledWith('run the tests')
    expect(screen.getByRole('button', { name: 'Copied' })).toBeInTheDocument()
  })

  it('copies the assistant message as its markdown', async () => {
    render(<ConversationItemView item={assistant} />)
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Copy message' })) })
    expect(writeText).toHaveBeenCalledWith('All green.\n\n```sh\nnpm test\n```')
  })

  it('copies a code block', async () => {
    render(<ConversationItemView item={assistant} />)
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Copy code' })) })
    expect(writeText).toHaveBeenCalledWith('npm test')
  })

  it('a refused clipboard on a code block is said too', async () => {
    writeText.mockRejectedValue(new Error('denied'))
    render(<ConversationItemView item={assistant} />)
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Copy code' })) })
    expect(screen.getByRole('alert')).toHaveTextContent('Not copied')
    expect(screen.queryByRole('button', { name: 'Copied' })).toBeNull()
  })

  it('copies a command', async () => {
    const item = {
      id: 't', kind: 'tool', name: 'Bash', tool_kind: 'command', title: 'ls -la', detail: { command: 'ls -la' },
    } as const
    render(<>{BashVisualizer({ item })}</>)
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Copy command' })) })
    expect(writeText).toHaveBeenCalledWith('ls -la')
  })

  it('a long-press on touch opens the copy action; a short touch does not', () => {
    vi.useFakeTimers()
    render(<ConversationItemView item={user} />)
    const key = screen.getByRole('button', { name: 'Copy message' })
    const text = screen.getByText(/run the tests/)
    expect(key).not.toHaveAttribute('data-armed')
    fireEvent.pointerDown(text, { pointerType: 'touch', clientX: 5, clientY: 5 })
    act(() => { vi.advanceTimersByTime(200) })
    fireEvent.pointerUp(text, { pointerType: 'touch' })
    act(() => { vi.advanceTimersByTime(600) })
    expect(key).not.toHaveAttribute('data-armed')
    fireEvent.pointerDown(text, { pointerType: 'touch', clientX: 5, clientY: 5 })
    act(() => { vi.advanceTimersByTime(600) })
    expect(key).toHaveAttribute('data-armed', 'true')
  })

  it('the key is focusable by keyboard even where it is hidden', () => {
    render(<ConversationItemView item={user} />)
    const key = screen.getByRole('button', { name: 'Copy message' })
    expect(key.className).not.toMatch(/invisible|hidden/)
    key.focus()
    expect(document.activeElement).toBe(key)
  })

  it('a drifting finger is a scroll, not a long-press', () => {
    vi.useFakeTimers()
    render(<ConversationItemView item={user} />)
    const text = screen.getByText(/run the tests/)
    fireEvent.pointerDown(text, { pointerType: 'touch', clientX: 5, clientY: 5 })
    fireEvent.pointerMove(text, { pointerType: 'touch', clientX: 5, clientY: 60 })
    act(() => { vi.advanceTimersByTime(700) })
    expect(screen.getByRole('button', { name: 'Copy message' })).not.toHaveAttribute('data-armed')
  })

  it('a refused clipboard is said, not shown as a copy', async () => {
    writeText.mockRejectedValue(new Error('denied'))
    render(<ConversationItemView item={user} />)
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Copy message' })) })
    expect(screen.getByRole('alert')).toHaveTextContent('Not copied')
  })
})

describe('Fork from here', () => {
  const prompt: ChatItem = { id: 'u', kind: 'user', text: 'run the tests', fork_at: '1b4e28ba-2fa1-41d2-883f-0016d3cca427' }
  const withFork = (item: ChatItem, fork: (at: string) => void) => (
    <ForkAtContext.Provider value={{ fork }}>
      <ConversationItemView item={item} />
    </ForkAtContext.Provider>
  )

  it("sits beside Copy on a prompt and hands over only the prompt's fork_at", () => {
    const fork = vi.fn()
    render(withFork(prompt, fork))
    const key = screen.getByRole('button', { name: 'Fork from here' })
    expect(screen.getByRole('button', { name: 'Copy message' })).toBeInTheDocument()
    fireEvent.click(key)
    expect(fork).toHaveBeenCalledTimes(1)
    expect(fork).toHaveBeenCalledWith('1b4e28ba-2fa1-41d2-883f-0016d3cca427')
    expect(writeText).not.toHaveBeenCalled()
  })

  it('is not there without a fork point, or outside a chat that can fork', () => {
    const { unmount } = render(withFork(user, vi.fn()))
    expect(screen.queryByRole('button', { name: 'Fork from here' })).toBeNull()
    expect(screen.getByRole('button', { name: 'Copy message' })).toBeInTheDocument()
    unmount()
    render(<ConversationItemView item={prompt} />)
    expect(screen.queryByRole('button', { name: 'Fork from here' })).toBeNull()
  })

  it('a long-press on touch opens it with Copy', () => {
    vi.useFakeTimers()
    render(withFork(prompt, vi.fn()))
    const key = screen.getByRole('button', { name: 'Fork from here' })
    expect(key).not.toHaveAttribute('data-armed')
    fireEvent.pointerDown(screen.getByText(/run the tests/), { pointerType: 'touch', clientX: 5, clientY: 5 })
    act(() => { vi.advanceTimersByTime(600) })
    expect(key).toHaveAttribute('data-armed', 'true')
    expect(screen.getByRole('button', { name: 'Copy message' })).toHaveAttribute('data-armed', 'true')
  })
})
