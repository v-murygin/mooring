import { useState } from 'react'
import { Bell, BellOff, MessageCircle, Unlink } from 'lucide-react'

import { ApiError } from '@/api/client'
import { setMuted, unlinkChat, type TelegramChat } from '@/api/telegram'
import { Confirm } from '@/components/Confirm'
import { IconAction } from '@/components/IconAction'
import { Item } from '@/components/ItemGroup'
import { LinkChatDialog } from '@/components/LinkChatDialog'
import { Notice } from '@/components/Notice'
import { toneText } from '@/lib/tone'

const linkedOn = (iso: string) =>
  new Date(iso).toLocaleDateString('en-US', { month: 'short', day: 'numeric' })

/** The person's name without the `(@handle)` Telegram's title ends with. */
const shortName = (title: string) => title.replace(/ \(@\w+\)$/, '')

const failure = (err: unknown, fallback: string) =>
  err instanceof ApiError && err.detail ? err.detail : fallback

/** What the Telegram card's footer says about linked chats. */
export function chatsFooter(botName: string, count: number): string {
  return count === 0
    ? `No chat is linked yet. Send /start to ${botName} in Telegram, then Link a chat with the code it answers.`
    : 'A linked chat gets the notices and can control Mooring. The bell turns its notices off.'
}

/** The rows under the bot in Settings > Telegram: every chat linked to it, its Notices bell
 *  (off keeps full control but sends it nothing) and Unlink, then Link a chat and its dialog. */
export function TelegramChats({ botName, chats, onChanged }: {
  botName: string
  chats: TelegramChat[]
  onChanged: () => void
}) {
  const [linking, setLinking] = useState(false)
  const [unlinking, setUnlinking] = useState<TelegramChat | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function act(work: () => Promise<unknown>, fallback: string) {
    setBusy(true)
    setError(null)
    try {
      await work()
    } catch (err) {
      setError(failure(err, fallback))
    } finally {
      setBusy(false)
      onChanged()
    }
  }

  return (
    <>
        {chats.map((chat) => (
          <Item
            key={chat.chat_id}
            icon={<MessageCircle aria-hidden="true" strokeWidth={1.75} />}
            title={chat.title}
            subtitle={
              <>
                linked {linkedOn(chat.linked_at)}
                {chat.muted && ' · notices off'}
                {chat.refusing && (
                  <>
                    <br />
                    <span className={toneText.warn}>Telegram refuses to deliver to this chat (blocked the bot?)</span>
                  </>
                )}
              </>
            }
            right={
              <>
                <IconAction
                  label={`Notices for ${chat.title}`}
                  pressed={!chat.muted}
                  disabled={busy}
                  onClick={() => void act(() => setMuted(chat.chat_id, !chat.muted), 'Could not change the chat')}
                >
                  {chat.muted
                    ? <BellOff aria-hidden="true" strokeWidth={1.75} />
                    : <Bell aria-hidden="true" strokeWidth={1.75} />}
                </IconAction>
                <IconAction label={`Unlink ${chat.title}`} destructive disabled={busy} onClick={() => setUnlinking(chat)}>
                  <Unlink aria-hidden="true" strokeWidth={1.75} />
                </IconAction>
              </>
            }
          />
        ))}
        <Item title="Link a chat" onClick={() => setLinking(true)} />
      {error && <li className="px-4 pb-2.5"><Notice>{error}</Notice></li>}
      <LinkChatDialog botName={botName} open={linking} onOpenChange={setLinking} onLinked={onChanged} />
      {unlinking && (
        <Confirm
          title={`Unlink ${shortName(unlinking.title)}?`}
          detail="This chat stops getting notices and can no longer control Mooring."
          confirmLabel="Unlink"
          destructive
          onCancel={() => setUnlinking(null)}
          onConfirm={() => {
            const chat = unlinking
            setUnlinking(null)
            void act(() => unlinkChat(chat.chat_id), 'Could not unlink the chat')
          }}
        />
      )}
    </>
  )
}
