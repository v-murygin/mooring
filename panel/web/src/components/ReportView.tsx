import type { SessionDetail } from '@/api/sessions'
import { Markdown } from '@/chat/render/Markdown'
import { Fold, JsonBlock } from '@/chat/render/RawJson'
import { Section } from '@/components/Section'
import { StatusChip } from '@/components/StatusChip'
import { Well } from '@/components/Surface'
import { statusTone } from '@/lib/tone'

type Attachment = { name: string; status?: string; dropped?: string }

function named(value: unknown): value is Attachment {
  return !!value && typeof value === 'object' && typeof (value as Attachment).name === 'string'
}

/** The session's final report (`wm report`): its status, the summary as
 *  markdown, and the attached checks - by name and status where the agent gave
 *  them, otherwise as collapsed JSON, so an attachment of any shape still
 *  reads. Nothing when the session never reported. */
export function ReportView({ session }: { session: SessionDetail['session'] }) {
  const { report, report_status: status, report_attachments: attachments } = session
  const list = Array.isArray(attachments) ? attachments : []
  if (!report && !status && list.length === 0) return null
  return (
    <Section
      title="Report"
      tone={status ? statusTone(status) : undefined}
      action={status ? <StatusChip status={status} /> : undefined}
    >
      <div className="space-y-3">
        {report ? (
          <Well><div className="min-w-0 break-words text-body"><Markdown text={report} /></div></Well>
        ) : (
          <p className="text-body text-muted-foreground">No summary.</p>
        )}
        {list.length > 0 && (
          <ul className="space-y-2">
            {list.map((item, i) => (
              <li key={i} className="min-w-0 text-body">
                {named(item) ? (
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="machine break-all">{item.name}</span>
                    {typeof item.status === 'string' && <StatusChip status={item.status} />}
                    {typeof item.dropped === 'string' && (
                      <span className="text-meta text-muted-foreground">{item.dropped}</span>
                    )}
                    <Fold summary={<span className="text-meta text-muted-foreground">raw</span>}>
                      {() => <JsonBlock value={item} />}
                    </Fold>
                  </div>
                ) : (
                  <Fold summary={<span className="machine text-meta">attachment {i + 1}</span>}>
                    {() => <JsonBlock value={item} />}
                  </Fold>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>
    </Section>
  )
}
