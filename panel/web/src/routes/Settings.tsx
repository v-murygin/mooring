import { PageHeader, PageShell } from '@/components/PageShell'
import { Section } from '@/components/Section'
import { ThemeToggle } from '@/components/ThemeToggle'

export function Settings() {
  return (
    <PageShell>
      <div className="flex flex-col gap-6">
        <PageHeader title="Settings" />
        <Section title="Theme">
          <ThemeToggle />
        </Section>
      </div>
    </PageShell>
  )
}
