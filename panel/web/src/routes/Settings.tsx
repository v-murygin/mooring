// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/SettingsView.tsx (MIT)

import { CalendarClock, HeartPulse, Monitor } from 'lucide-react'

import { Brand } from '@/components/Brand'
import { Item, ItemGroup } from '@/components/ItemGroup'
import { PageHeader, PageShell } from '@/components/PageShell'
import { PushSettings } from '@/components/PushSettings'
import { ThemeToggle } from '@/components/ThemeToggle'

export function Settings() {
  return (
    <PageShell>
      <div className="flex flex-col gap-6">
        <PageHeader title="Settings" />
        <div className="flex flex-col items-center gap-1 py-2 text-center">
          <Brand className="[&>span]:hidden [&>svg]:size-14" />
          <p className="text-lead font-semibold">workflow-murygin</p>
          <p className="text-meta text-muted-foreground">Agents on your Macs</p>
        </div>
        <ItemGroup title="System">
          <Item to="/machines" chevron title="Machines" icon={<Monitor aria-hidden="true" strokeWidth={1.75} />} />
          <Item to="/schedules" chevron title="Schedules" icon={<CalendarClock aria-hidden="true" strokeWidth={1.75} />} />
          <Item to="/health" chevron title="Health" icon={<HeartPulse aria-hidden="true" strokeWidth={1.75} />} />
        </ItemGroup>
        <section aria-labelledby="settings-push" className="flex flex-col gap-1.5">
          <h2 id="settings-push" className="px-4 text-meta font-medium text-muted-foreground text-balance">
            Notifications on this device
          </h2>
          <PushSettings />
        </section>
        <ThemeToggle />
      </div>
    </PageShell>
  )
}
