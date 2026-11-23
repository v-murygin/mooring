import { useState } from 'react'

import { ApiError } from '@/api/client'
import { setMuted, unlinkChat, type TelegramChat } from '@/api/telegram'
import { Confirm } from '@/components/Confirm'
import { Item, ItemGroup } from '@/components/ItemGroup'
import { LinkChatDialog } from '@/components/LinkChatDialog'
import { Notice } from '@/components/Notice'
import { Toggle } from '@/components/Toggle'
import { Button } from '@/components/ui/button'
import { toneText } from '@/lib/tone'

const linkedOn = (iso: string) =>
  new Date(iso).toLocaleDateString('en-US', { month: 'short', day: 'numeric' })

/** The person's name without the `(@handle)` Telegram's title ends with. */
const shortName = (title: string) => title.replace(/ \(@\w+\)$/, '')

const failure = (err: unknown, fallback: string) =>
  err instanceof ApiError && err.detail ? err.detail : fallback

/** Settings > Telegram > Chats: every chat linked to the bot, its Notices switch (off keeps
 *  full control but sends it nothing) and Unlink, and the Link a chat dialog. */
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
    <div className="flex flex-col gap-1.5">
      <ItemGroup
        title="Chats"
        footer={chats.length === 0
          ? `No chat is linked yet. Send /start to ${botName} in Telegram, then enter the code it answers with.`
          : undefined}
      >
        {chats.map((chat) => (
          <Item
            key={chat.chat_id}
            title={chat.title}
            subtitle={
              <>
                linked {linkedOn(chat.linked_at)}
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
                <Toggle
                  size="sm"
                  pressed={!chat.muted}
                  onToggle={() => {
                    if (!busy) void act(() => setMuted(chat.chat_id, !chat.muted), 'Could not change the chat')
                  }}
                >
                  Notices{' '}<span className="sr-only">for {chat.title}</span>
                </Toggle>
                <Button
                  type="button"
                  variant="ghost"
                  size="sm"
                  disabled={busy}
                  aria-label={`Unlink ${chat.title}`}
                  onClick={() => setUnlinking(chat)}
                >
                  Unlink
                </Button>
              </>
            }
          />
        ))}
        <Item title="Link a chat" onClick={() => setLinking(true)} />
      </ItemGroup>
      {error && <Notice>{error}</Notice>}
      <LinkChatDialog botName={botName} open={linking} onOpenChange={setLinking} onLinked={onChanged} />
      {unlinking && (
        <Confirm
          title={`Unlink ${shortName(unlinking.title)}?`}
          detail="This chat stops getting notices and can no longer control Tether."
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
    </div>
  )
}
