// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/SettingsView.tsx (MIT)

import { CalendarClock, HeartPulse, Monitor } from 'lucide-react'

import { botName, getBot, listChats } from '@/api/telegram'
import { Brand } from '@/components/Brand'
import { Item, ItemGroup } from '@/components/ItemGroup'
import { Loading } from '@/components/Loading'
import { Notice } from '@/components/Notice'
import { PageHeader, PageShell } from '@/components/PageShell'
import { PushSettings } from '@/components/PushSettings'
import { TelegramBot } from '@/components/TelegramBot'
import { chatsFooter, TelegramChats } from '@/components/TelegramChats'
import { ThemeToggle } from '@/components/ThemeToggle'
import { usePoll } from '@/usePoll'

/** Settings > Telegram: one card, the owner's own bot and under it the chats linked to it. */
function TelegramSettings() {
  const bot = usePoll(getBot)
  const chats = usePoll(listChats)
  const refresh = () => {
    void bot.refresh()
    void chats.refresh()
  }
  return (
    <section aria-labelledby="settings-telegram" className="flex flex-col gap-1.5">
      <h2 id="settings-telegram" className="px-4 text-meta font-medium text-muted-foreground text-balance">
        Telegram
      </h2>
      {bot.data === null ? (
        bot.error ? <Notice>{bot.error.message || 'Could not load the Telegram settings'}</Notice> : <Loading level="block" />
      ) : (
        <div className="flex flex-col gap-1.5">
          <TelegramBot
            bot={bot.data}
            chatCount={chats.data?.length ?? null}
            onChanged={refresh}
            footer={bot.data.configured && chats.data !== null ? chatsFooter(botName(bot.data), chats.data.length) : undefined}
          >
            {bot.data.configured && chats.data !== null && (
              <TelegramChats botName={botName(bot.data)} chats={chats.data} onChanged={refresh} />
            )}
          </TelegramBot>
          {bot.data.configured && chats.data === null && chats.error && (
            <Notice>{chats.error.message || 'Could not load the linked chats'}</Notice>
          )}
        </div>
      )}
    </section>
  )
}

export function Settings() {
  return (
    <PageShell>
      <div className="flex flex-col gap-6">
        <PageHeader title="Settings" />
        <div className="flex flex-col items-center gap-1 py-2 text-center">
          <Brand className="[&>span]:hidden [&>svg]:size-14" />
          <p className="text-lead font-semibold">Mooring Panel</p>
          <p className="text-meta text-muted-foreground">Agents on your Macs</p>
        </div>
        <ItemGroup title="System">
          <Item to="/machines" chevron title="Machines" icon={<Monitor aria-hidden="true" strokeWidth={1.75} />} />
          <Item to="/schedules" chevron title="Schedules" icon={<CalendarClock aria-hidden="true" strokeWidth={1.75} />} />
          <Item to="/health" chevron title="Health" icon={<HeartPulse aria-hidden="true" strokeWidth={1.75} />} />
        </ItemGroup>
        <section aria-labelledby="settings-push" className="flex flex-col gap-1.5">
          <h2 id="settings-push" className="px-4 text-meta font-medium text-muted-foreground text-balance">
            Push notifications
          </h2>
          <PushSettings />
        </section>
        <TelegramSettings />
        <ThemeToggle />
      </div>
    </PageShell>
  )
}
