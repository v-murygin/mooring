import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'

import { ApiError } from '@/api/client'

const api = vi.hoisted(() => ({ linkChat: vi.fn() }))
vi.mock('@/api/telegram', () => api)

import { LinkChatDialog } from './LinkChatDialog'

let onLinked: ReturnType<typeof vi.fn<() => void>>
let onOpenChange: ReturnType<typeof vi.fn<(open: boolean) => void>>

beforeEach(() => {
  onLinked = vi.fn<() => void>()
  onOpenChange = vi.fn<(open: boolean) => void>()
  api.linkChat.mockResolvedValue({ chat_id: 42, title: 'Ops chat' })
})

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

const mount = () =>
  render(<LinkChatDialog botName="@mybot" open onOpenChange={onOpenChange} onLinked={onLinked} />)
const field = () => screen.getByLabelText('Code') as HTMLInputElement
const link = () => screen.getByRole('button', { name: 'Link' })

async function enter(code: string) {
  fireEvent.change(field(), { target: { value: code } })
  await act(async () => { fireEvent.click(link()) })
}

describe('LinkChatDialog', () => {
  it('says where the code comes from, and the full-control line under the field', () => {
    mount()
    const dialog = screen.getByRole('dialog', { name: 'Link a chat' })
    expect(dialog).toHaveTextContent(
      'Send /start to @mybot in the chat you want to link. Enter the code the bot answers with.')
    expect(field()).toHaveAttribute('placeholder', 'XXXX-XXXX')
    expect(field()).toHaveAttribute('autocomplete', 'off')
    const line = screen.getByText('A linked chat can do everything you can do in Mooring.')
    expect(field().compareDocumentPosition(line) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeInTheDocument()
    expect(link()).toBeDisabled()
  })

  it.each(['BRW6-K5HH', 'brw6k5hh', 'Brw6-k5hh', ' brw6 k5hh '])('dash and case are optional: %s', async (typed) => {
    mount()
    await enter(typed)
    expect(api.linkChat).toHaveBeenCalledWith('BRW6-K5HH')
    expect(onLinked).toHaveBeenCalledTimes(1)
    expect(onOpenChange).toHaveBeenCalledWith(false)
  })

  it('Link waits for eight symbols', () => {
    mount()
    fireEvent.change(field(), { target: { value: 'BRW6-K5H' } })
    expect(link()).toBeDisabled()
    fireEvent.change(field(), { target: { value: 'BRW6-K5HH' } })
    expect(link()).toBeEnabled()
  })

  it.each([
    [400, 'This code is not valid or has expired - send /start again'],
    [429, 'Too many tries - wait a few minutes'],
  ])('a %i reads %s under the field and the dialog stays open', async (status, text) => {
    api.linkChat.mockRejectedValue(new ApiError('error', status, 'core words'))
    mount()
    await enter('BRW6-K5HH')
    expect(screen.getByRole('alert')).toHaveTextContent(text)
    expect(field().compareDocumentPosition(screen.getByRole('alert')) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(onLinked).not.toHaveBeenCalled()
    expect(onOpenChange).not.toHaveBeenCalledWith(false)
  })

  it('Cancel closes without a call', async () => {
    mount()
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Cancel' })) })
    expect(onOpenChange).toHaveBeenCalledWith(false)
    expect(api.linkChat).not.toHaveBeenCalled()
  })
})
