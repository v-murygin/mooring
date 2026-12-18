import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'

import { ApiError } from '@/api/client'
import type { TelegramBotView } from '@/api/telegram'

const api = vi.hoisted(() => ({
  saveBot: vi.fn(),
  removeBot: vi.fn(),
  sendTest: vi.fn(),
}))
vi.mock('@/api/telegram', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/telegram')>()), ...api,
}))

import { TelegramBot } from './TelegramBot'

const TOKEN = '123456789:AAH' + 'x'.repeat(32)
const CHECKED = new Date(2026, 10, 22, 10, 42).toISOString()

const view = (extra: Partial<TelegramBotView> = {}): TelegramBotView => ({
  configured: true, source: 'panel', bot_id: 123456789, username: 'mybot', token_readable: true,
  status: { ok: true, username: 'mybot', error: null, at: CHECKED }, ...extra,
})
const NO_BOT = view({ configured: false, source: null, bot_id: null, username: null, token_readable: false, status: null })
const ENV = view({
  configured: false, source: 'env', bot_id: null, token_readable: false,
  status: { ok: true, username: 'mybot', error: null, at: CHECKED },
})

let onChanged: ReturnType<typeof vi.fn<() => void>>

beforeEach(() => {
  onChanged = vi.fn<() => void>()
  api.saveBot.mockResolvedValue(view())
  api.removeBot.mockResolvedValue(NO_BOT)
  api.sendTest.mockResolvedValue({ chats: 2 })
})

afterEach(() => {
  cleanup()
  vi.clearAllMocks()
})

const mount = (bot: TelegramBotView, chatCount: number | null = 1) =>
  render(<TelegramBot bot={bot} chatCount={chatCount} onChanged={onChanged} />)
const field = () => screen.getByLabelText('Bot token') as HTMLInputElement
const button = (name: string) => screen.getByRole('button', { name })

async function enter(token: string) {
  fireEvent.change(field(), { target: { value: token } })
  await act(async () => { fireEvent.click(button('Save')) })
}

describe('TelegramBot', () => {
  it('no bot: the BotFather line and a password field for the token', () => {
    mount(NO_BOT)
    expect(screen.getByText('No bot yet. In Telegram, create one with @BotFather (/newbot), then paste its token here.')).toBeInTheDocument()
    expect(field()).toHaveAttribute('type', 'password')
    expect(field()).toHaveAttribute('autocomplete', 'off')
    expect(field()).toHaveAttribute('spellcheck', 'false')
    expect(button('Save')).toBeDisabled()
    expect(screen.queryByRole('button', { name: 'Send test message' })).toBeNull()
  })

  it('the token field stays masked and out of the password manager', async () => {
    mount(NO_BOT)
    const expected = {
      type: 'password', autocomplete: 'off', spellcheck: 'false', autocorrect: 'off', autocapitalize: 'off',
      'data-1p-ignore': '', 'data-lpignore': 'true', 'data-form-type': 'other',
    }
    for (const [name, value] of Object.entries(expected)) expect(field()).toHaveAttribute(name, value)
    cleanup()
    mount(view())
    await act(async () => { fireEvent.click(button('Replace token')) })
    for (const [name, value] of Object.entries(expected)) expect(field()).toHaveAttribute(name, value)
  })

  it('saving: the check line and no actions while Telegram is asked', async () => {
    let finish: (answer: TelegramBotView) => void = () => {}
    api.saveBot.mockReturnValue(new Promise((resolve) => { finish = resolve }))
    mount(NO_BOT)
    await enter(TOKEN)
    expect(screen.getByText('Checking the token with Telegram')).toBeInTheDocument()
    expect(screen.queryByRole('button')).toBeNull()
    await act(async () => { finish(view()) })
    expect(onChanged).toHaveBeenCalledTimes(1)
  })

  it('the token leaves only through saveBot and is never shown after Save', async () => {
    const { rerender } = mount(NO_BOT)
    await enter(` ${TOKEN} `)
    expect(api.saveBot).toHaveBeenCalledWith(TOKEN, false)
    rerender(<TelegramBot bot={view()} chatCount={1} onChanged={onChanged} />)
    expect(document.body.innerHTML).not.toContain(TOKEN.split(':')[1])
    expect(screen.queryByLabelText('Bot token')).toBeNull()
    await act(async () => { fireEvent.click(button('Replace token')) })
    expect(field().value).toBe('')
    expect(document.body.innerHTML).not.toContain(TOKEN.split(':')[1])
  })

  it.each([
    [400, 'This is not a bot token'],
    [400, 'Telegram does not accept this token'],
    [504, 'Telegram did not answer - try again'],
  ])('a %i save error reads %s and the field is empty again', async (status, detail) => {
    api.saveBot.mockRejectedValue(new ApiError('error', status, detail))
    mount(NO_BOT)
    await enter(TOKEN)
    expect(screen.getByRole('alert')).toHaveTextContent(detail)
    expect(field().value).toBe('')
    expect(onChanged).not.toHaveBeenCalled()
  })

  it('connected and running: the bot name and the time of the last check', () => {
    mount(view())
    expect(screen.getByText(/Connected as/)).toHaveTextContent('Connected as @mybot')
    expect(screen.getByText('@mybot').tagName).toBe('STRONG')
    expect(screen.getByText('The bot is running · checked 10:42')).toBeInTheDocument()
    for (const name of ['Send test message', 'Replace token', 'Remove bot']) {
      expect(button(name)).toBeEnabled()
    }
  })

  it.each([
    ['waiting for the service', view({ status: null }), 'Waiting for the bot service to pick up this token'],
    ['refused by Telegram', view({ status: { ok: false, username: null, error: 'Unauthorized', at: CHECKED } }),
      'Telegram refuses this token - it may have been revoked. Paste a new one.'],
    ['unreadable here', view({ token_readable: false }), 'The saved bot token cannot be read on this server. Paste it again.'],
  ])('connected, %s', (_name, bot, line) => {
    mount(bot)
    expect(screen.getByText(/Connected as/)).toHaveTextContent('Connected as @mybot')
    expect(screen.getByText(line)).toBeInTheDocument()
  })

  it('env only: the server settings line and only Replace token', async () => {
    mount(ENV)
    expect(screen.getByText(/Connected as/)).toHaveTextContent(
      'Connected as @mybot from the server settings. Save it here to manage it from the panel.')
    expect(screen.getAllByRole('button').map((b) => b.getAttribute('aria-label'))).toEqual(['Replace token'])
    await act(async () => { fireEvent.click(button('Replace token')) })
    expect(field()).toBeInTheDocument()
    await act(async () => { fireEvent.click(button('Cancel')) })
    expect(screen.queryByLabelText('Bot token')).toBeNull()
  })

  it('replacing with the same bot saves straight away', async () => {
    mount(view())
    await act(async () => { fireEvent.click(button('Replace token')) })
    await enter(TOKEN)
    expect(api.saveBot).toHaveBeenCalledTimes(1)
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(onChanged).toHaveBeenCalledTimes(1)
  })

  it('a different bot asks Switch to @newbot? first', async () => {
    api.saveBot.mockResolvedValueOnce({ switch_to: 'newbot' })
    mount(view())
    await act(async () => { fireEvent.click(button('Replace token')) })
    await enter('987654321:BBH' + 'y'.repeat(32))
    const dialog = screen.getByRole('dialog', { name: 'Switch to @newbot?' })
    expect(dialog).toHaveTextContent(
      'This is a different bot. Every linked chat is unlinked and must send /start to @newbot and be linked again.')
    expect(onChanged).not.toHaveBeenCalled()
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeInTheDocument()
    await act(async () => { fireEvent.click(button('Switch bot')) })
    expect(api.saveBot).toHaveBeenLastCalledWith('987654321:BBH' + 'y'.repeat(32), true)
    expect(onChanged).toHaveBeenCalledTimes(1)
  })

  it('cancelling the switch saves nothing', async () => {
    api.saveBot.mockResolvedValueOnce({ switch_to: 'newbot' })
    mount(view())
    await act(async () => { fireEvent.click(button('Replace token')) })
    await enter('987654321:BBH' + 'y'.repeat(32))
    await act(async () => { fireEvent.click(screen.getAllByRole('button', { name: 'Cancel' })[0]) })
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(api.saveBot).toHaveBeenCalledTimes(1)
    expect(onChanged).not.toHaveBeenCalled()
  })

  it('Remove bot asks first with the full text', async () => {
    mount(view())
    await act(async () => { fireEvent.click(button('Remove bot')) })
    const dialog = screen.getByRole('dialog', { name: 'Remove @mybot?' })
    expect(dialog).toHaveTextContent(
      'Mooring stops sending to Telegram and every linked chat is unlinked. The bot itself stays in Telegram; delete it with @BotFather if you no longer need it.')
    expect(api.removeBot).not.toHaveBeenCalled()
    const confirm = screen.getAllByRole('button', { name: 'Remove bot' }).at(-1)!
    await act(async () => { fireEvent.click(confirm) })
    expect(api.removeBot).toHaveBeenCalledTimes(1)
    expect(onChanged).toHaveBeenCalledTimes(1)
  })

  it('Send test message reads Sent to 2 chats, or is disabled with Link a chat first', async () => {
    const { rerender } = mount(view(), 2)
    await act(async () => { fireEvent.click(button('Send test message')) })
    expect(api.sendTest).toHaveBeenCalledTimes(1)
    expect(screen.getByText('Sent to 2 chats')).toBeInTheDocument()

    rerender(<TelegramBot bot={view()} chatCount={0} onChanged={onChanged} />)
    expect(button('Send test message')).toBeDisabled()
    expect(button('Send test message')).toHaveAttribute('title', 'Link a chat first')
  })

  it('Send test message waits while the chats are not read yet', () => {
    mount(view(), null)
    expect(button('Send test message')).toBeDisabled()
    expect(button('Send test message')).toHaveAttribute('title', 'Send test message')
  })

  it('the check time is English 24-hour whatever the browser locale', () => {
    const spy = vi.spyOn(Date.prototype, 'toLocaleTimeString')
    mount(view())
    expect(spy).toHaveBeenCalledWith('en-US', { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })
    spy.mockRestore()
  })

  it('one chat is Sent to 1 chat', async () => {
    api.sendTest.mockResolvedValue({ chats: 1 })
    mount(view(), 1)
    await act(async () => { fireEvent.click(button('Send test message')) })
    expect(screen.getByText('Sent to 1 chat')).toBeInTheDocument()
  })
})
