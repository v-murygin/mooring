import { fetchJson } from '@/api/client'

/** The bot service's last check of the saved token; `at` is when it reported. */
export interface BotStatus {
  ok: boolean
  username: string | null
  error: string | null
  at: string
}

/** The bot as core shows it - never the token. `source: 'env'` is a bot the service runs from
 *  its server settings that was never saved in the panel. */
export interface TelegramBotView {
  configured: boolean
  source: 'panel' | 'env_import' | 'env' | null
  bot_id: number | null
  username: string | null
  token_readable: boolean
  status: BotStatus | null
}

export interface TelegramChat {
  chat_id: number
  title: string
  muted: boolean
  linked_at: string
  /** Telegram keeps refusing deliveries to this chat (the user blocked the bot?). */
  refusing: boolean
}

/** Saved, or not yet: the token is another bot's than the saved one, named here, and is
 *  saved only when sent again with `switchBot`. */
export type SaveBotAnswer = TelegramBotView | { switch_to: string }

const send = <T>(method: string, path: string, body?: unknown) =>
  fetchJson<T>(path, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })

export const getBot = () => fetchJson<TelegramBotView>('/telegram/bot')

/** The one request that carries the token out of the browser. */
export const saveBot = (token: string, switchBot = false) =>
  send<SaveBotAnswer>('PUT', '/telegram/bot', switchBot ? { token, switch: true } : { token })

export const removeBot = () => send<TelegramBotView>('DELETE', '/telegram/bot')

export const sendTest = () => send<{ chats: number }>('POST', '/telegram/test', {})

export async function listChats(): Promise<TelegramChat[]> {
  const data = await fetchJson<{ chats: TelegramChat[] }>('/telegram/chats')
  return data.chats
}

export const linkChat = (code: string) =>
  send<{ chat_id: number; title: string }>('POST', '/telegram/chats/link', { code })

export const setMuted = (chatId: number, muted: boolean) =>
  send<TelegramChat>('PATCH', `/telegram/chats/${chatId}`, { muted })

export async function unlinkChat(chatId: number): Promise<void> {
  await send('DELETE', `/telegram/chats/${chatId}`)
}

/** How the panel names the bot: `@mybot`, or its id before the service has read its name. */
export const botName = (bot: Pick<TelegramBotView, 'bot_id' | 'username'>) =>
  bot.username ? `@${bot.username}` : `bot ${bot.bot_id}`
