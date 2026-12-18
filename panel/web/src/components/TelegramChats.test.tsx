import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'

import type { TelegramChat } from '@/api/telegram'

const api = vi.hoisted(() => ({
  setMuted: vi.fn(),
  unlinkChat: vi.fn(),
  linkChat: vi.fn(),
}))
vi.mock('@/api/telegram', () => api)

import { chatsFooter, TelegramChats } from './TelegramChats'

const chat = (chat_id: number, title: string, extra: Partial<TelegramChat> = {}): TelegramChat => ({
  chat_id, title, muted: false, linked_at: new Date(2026, 10, 22, 9, 0).toISOString(), refusing: false, ...extra,
})

let onChanged: ReturnType<typeof vi.fn<() => void>>

beforeEach(() => {
  onChanged = vi.fn<() => void>()
  api.setMuted.mockResolvedValue({})
  api.unlinkChat.mockResolvedValue(undefined)
})

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

const mount = (chats: TelegramChat[]) =>
  render(<TelegramChats botName="@mybot" chats={chats} onChanged={onChanged} />)
const rowOf = (title: string) => screen.getByText(title).closest('li') as HTMLElement

describe('TelegramChats', () => {
  it('the empty text names the bot', () => {
    mount([])
    expect(chatsFooter('@mybot', 0)).toBe(
      'No chat is linked yet. Send /start to @mybot in Telegram, then Link a chat with the code it answers.')
    expect(chatsFooter('@mybot', 1)).toMatch(/gets the notices and can control Mooring/)
    expect(screen.getByRole('button', { name: 'Link a chat' })).toBeInTheDocument()
  })

  it('a row per chat: the title, linked date, the Notices switch and Unlink', () => {
    mount([chat(42, 'Alex Doe (@alex)'), chat(-7, 'Second phone', { muted: true })])
    const first = rowOf('Alex Doe (@alex)')
    expect(within(first).getByText('linked Nov 22')).toBeInTheDocument()
    const notices = within(first).getByRole('button', { name: 'Notices for Alex Doe (@alex)' })
    expect(notices).toHaveAttribute('aria-pressed', 'true')
    expect(within(first).getByRole('button', { name: 'Unlink Alex Doe (@alex)' })).toBeInTheDocument()
    const second = rowOf('Second phone')
    expect(within(second).getByRole('button', { name: 'Notices for Second phone' })).toHaveAttribute('aria-pressed', 'false')
    expect(within(second).getByText(/notices off/)).toBeInTheDocument()
  })

  it('the Notices switch mutes and unmutes the chat', async () => {
    mount([chat(42, 'Ops chat'), chat(-7, 'Second phone', { muted: true })])
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Notices for Ops chat' })) })
    expect(api.setMuted).toHaveBeenLastCalledWith(42, true)
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Notices for Second phone' })) })
    expect(api.setMuted).toHaveBeenLastCalledWith(-7, false)
    expect(onChanged).toHaveBeenCalledTimes(2)
  })

  it('a second press while the first change is on its way sends nothing', async () => {
    let finish: () => void = () => {}
    api.setMuted.mockReturnValue(new Promise<void>((resolve) => { finish = resolve }))
    mount([chat(42, 'Ops chat')])
    const notices = screen.getByRole('button', { name: 'Notices for Ops chat' })
    await act(async () => { fireEvent.click(notices) })
    await act(async () => { fireEvent.click(notices) })
    expect(api.setMuted).toHaveBeenCalledTimes(1)
    await act(async () => { finish() })
  })

  it('Unlink asks first with the chat name, then unlinks', async () => {
    mount([chat(42, 'Alex Doe (@alex)')])
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Unlink Alex Doe (@alex)' })) })
    const dialog = screen.getByRole('dialog', { name: 'Unlink Alex Doe?' })
    expect(dialog).toHaveTextContent('This chat stops getting notices and can no longer control Mooring.')
    expect(within(dialog).getByRole('button', { name: 'Cancel' })).toBeInTheDocument()
    expect(api.unlinkChat).not.toHaveBeenCalled()
    await act(async () => { fireEvent.click(within(dialog).getByRole('button', { name: 'Unlink' })) })
    expect(api.unlinkChat).toHaveBeenCalledWith(42)
    expect(onChanged).toHaveBeenCalledTimes(1)
  })

  it('Cancel on the Unlink confirm keeps the chat', async () => {
    mount([chat(42, 'Ops chat')])
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Unlink Ops chat' })) })
    await act(async () => { fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel' })) })
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(api.unlinkChat).not.toHaveBeenCalled()
  })

  it("a refusing chat's row reads Telegram refuses to deliver to this chat (blocked the bot?)", () => {
    mount([chat(42, 'Ops chat', { refusing: true }), chat(43, 'Other')])
    expect(within(rowOf('Ops chat')).getByText('Telegram refuses to deliver to this chat (blocked the bot?)')).toBeInTheDocument()
    expect(within(rowOf('Other')).queryByText(/Telegram refuses/)).toBeNull()
  })

  it('Link a chat opens the dialog', async () => {
    mount([])
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Link a chat' })) })
    expect(screen.getByRole('dialog', { name: 'Link a chat' })).toBeInTheDocument()
  })
})
