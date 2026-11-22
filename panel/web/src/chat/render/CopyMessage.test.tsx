import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'

import type { ConversationItem } from '../model'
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

const user = { kind: 'user', key: 'u', text: 'run the tests' } as unknown as ConversationItem
const assistant = {
  kind: 'assistant', key: 'a',
  blocks: [{ type: 'text', text: 'All green.\n\n```sh\nnpm test\n```' }],
} as unknown as ConversationItem

describe('copy affordances (P11)', () => {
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
    render(<>{BashVisualizer({ toolUseId: 't', input: { command: 'ls -la' }, output: undefined, toolUseResult: undefined })}</>)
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
