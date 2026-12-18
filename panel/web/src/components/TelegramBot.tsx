import { useState, type FormEvent, type ReactNode } from 'react'
import { Bot, KeyRound, Send, Trash2 } from 'lucide-react'

import { ApiError } from '@/api/client'
import { botName, removeBot, saveBot, sendTest, type TelegramBotView } from '@/api/telegram'
import { Confirm } from '@/components/Confirm'
import { Field } from '@/components/Field'
import { IconAction } from '@/components/IconAction'
import { Item, ItemGroup } from '@/components/ItemGroup'
import { Notice } from '@/components/Notice'
import { PanelCard } from '@/components/Surface'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'

const checkedAt = (iso: string) =>
  new Date(iso).toLocaleTimeString('en-US', { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })

/** What the bot service last made of the saved token. */
function serviceLine(bot: TelegramBotView): string {
  if (!bot.token_readable) return 'The saved bot token cannot be read on this server. Paste it again.'
  if (bot.status === null) return 'Waiting for the bot service to pick up this token'
  if (!bot.status.ok) return 'Telegram refuses this token - it may have been revoked. Paste a new one.'
  return `The bot is running · checked ${checkedAt(bot.status.at)}`
}

const failure = (err: unknown, fallback: string) =>
  err instanceof ApiError && err.detail ? err.detail : fallback

/** The token field. It holds the token only until Save: the value is handed on and the field
 *  emptied in the same press, and nothing shows it again. */
function TokenForm({ error, onSave, onCancel }: {
  error: string | null
  onSave: (token: string) => void
  onCancel?: () => void
}) {
  const [token, setToken] = useState('')

  function submit(e: FormEvent) {
    e.preventDefault()
    const typed = token.trim()
    setToken('')
    onSave(typed)
  }

  return (
    <form onSubmit={submit} className="flex flex-col gap-3">
      <Field label="Bot token" htmlFor="telegram-bot-token">
        {/* The data- attributes keep 1Password, LastPass and Dashlane from offering to save it;
            browsers ignore autocomplete="off" on a password field. */}
        <Input id="telegram-bot-token" type="password" value={token} autoComplete="off"
          autoCorrect="off" autoCapitalize="off" spellCheck={false} className="machine"
          data-1p-ignore="" data-lpignore="true" data-form-type="other"
          onChange={(e) => setToken(e.target.value)} />
      </Field>
      {error && <Notice>{error}</Notice>}
      <div className="flex gap-2">
        <Button type="submit" disabled={!token.trim()}>Save</Button>
        {onCancel && <Button type="button" variant="ghost" onClick={onCancel}>Cancel</Button>}
      </div>
    </form>
  )
}

/** Settings > Telegram, the bot: paste a BotFather token, see what the bot service made of it,
 *  and from icons on its row send a test, replace or remove it. The token is never shown
 *  after Save. `children` are the linked chats' rows, drawn in the bot's own card under it. */
export function TelegramBot({ bot, chatCount, onChanged, footer, children }: {
  bot: TelegramBotView
  /** null while the chats are not read yet (or could not be). */
  chatCount: number | null
  onChanged: () => void
  footer?: ReactNode
  children?: ReactNode
}) {
  const [editing, setEditing] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [switching, setSwitching] = useState<{ token: string; username: string } | null>(null)
  const [removing, setRemoving] = useState(false)
  const [busy, setBusy] = useState(false)
  const [sent, setSent] = useState<string | null>(null)
  const name = botName(bot)
  const fromEnv = !bot.configured && bot.source === 'env' && bot.username !== null

  async function save(token: string, switchBot = false) {
    setSaving(true)
    setError(null)
    try {
      const answer = await saveBot(token, switchBot)
      if ('switch_to' in answer) {
        setSwitching({ token, username: answer.switch_to })
        return
      }
      setEditing(false)
      setSent(null)
      onChanged()
    } catch (err) {
      setError(failure(err, 'Could not save the token'))
    } finally {
      setSaving(false)
    }
  }

  async function run(work: () => Promise<void>, fallback: string) {
    setBusy(true)
    setError(null)
    try {
      await work()
    } catch (err) {
      setError(failure(err, fallback))
    } finally {
      setBusy(false)
    }
  }

  const test = () => run(async () => {
    const { chats } = await sendTest()
    setSent(`Sent to ${chats} ${chats === 1 ? 'chat' : 'chats'}`)
  }, 'Could not send the test message')

  const remove = () => run(async () => {
    await removeBot()
    setSent(null)
    onChanged()
  }, 'Could not remove the bot')

  const replacing = () => {
    setError(null)
    setEditing(true)
  }

  let body
  if (saving) {
    body = <PanelCard><p role="status" className="text-body text-muted-foreground">Checking the token with Telegram</p></PanelCard>
  } else if (!bot.configured && !fromEnv) {
    body = (
      <PanelCard>
        <div className="flex flex-col gap-3">
          <p className="text-body text-pretty">
            No bot yet. In Telegram, create one with @BotFather (/newbot), then paste its token here.
          </p>
          <TokenForm error={error} onSave={(token) => void save(token)} />
        </div>
      </PanelCard>
    )
  } else {
    const connected = (
      <>
        Connected as <strong className="font-semibold">{name}</strong>
        {fromEnv && ' from the server settings. Save it here to manage it from the panel.'}
      </>
    )
    body = (
      <>
        <ItemGroup footer={footer}>
          <Item
            icon={<Bot aria-hidden="true" strokeWidth={1.75} />}
            title={connected}
            subtitle={fromEnv ? undefined : sent ?? serviceLine(bot)}
            right={
              <>
                {!fromEnv && (
                  <IconAction
                    label="Send test message"
                    hint={chatCount === 0 ? 'Link a chat first' : undefined}
                    disabled={busy || chatCount === null || chatCount === 0}
                    onClick={() => void test()}
                  >
                    <Send aria-hidden="true" strokeWidth={1.75} />
                  </IconAction>
                )}
                <IconAction label="Replace token" disabled={busy || editing} onClick={replacing}>
                  <KeyRound aria-hidden="true" strokeWidth={1.75} />
                </IconAction>
                {!fromEnv && (
                  <IconAction label="Remove bot" destructive disabled={busy} onClick={() => setRemoving(true)}>
                    <Trash2 aria-hidden="true" strokeWidth={1.75} />
                  </IconAction>
                )}
              </>
            }
          />
          {children}
        </ItemGroup>
        {editing ? (
          <PanelCard>
            <TokenForm error={error} onSave={(token) => void save(token)}
              onCancel={() => { setEditing(false); setError(null) }} />
          </PanelCard>
        ) : error && <Notice>{error}</Notice>}
      </>
    )
  }

  return (
    <div className="flex flex-col gap-1.5">
      {body}
      {switching && (
        <Confirm
          title={`Switch to @${switching.username}?`}
          detail={`This is a different bot. Every linked chat is unlinked and must send /start to @${switching.username} and be linked again.`}
          confirmLabel="Switch bot"
          destructive
          onCancel={() => setSwitching(null)}
          onConfirm={() => {
            const { token } = switching
            setSwitching(null)
            void save(token, true)
          }}
        />
      )}
      {removing && (
        <Confirm
          title={`Remove ${name}?`}
          detail="Mooring stops sending to Telegram and every linked chat is unlinked. The bot itself stays in Telegram; delete it with @BotFather if you no longer need it."
          confirmLabel="Remove bot"
          destructive
          onCancel={() => setRemoving(false)}
          onConfirm={() => {
            setRemoving(false)
            void remove()
          }}
        />
      )}
    </div>
  )
}
