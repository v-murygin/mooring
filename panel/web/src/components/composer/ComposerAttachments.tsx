import { useEffect, useRef } from 'react'
import { CircleX, FileText, RotateCw, WifiOff, X } from 'lucide-react'

import { useComposer } from '@/components/composer/ComposerContext'
import { Button } from '@/components/ui/button'
import { toneText } from '@/lib/tone'
import {
  clearSent, enter, leave, MAC_OFFLINE, markInserted, useUploads, withoutPath, type UploadItem,
} from '@/lib/useUploads'
import { cn } from '@/lib/utils'

function StateLine({ item }: { item: UploadItem }) {
  if (item.state === 'failed') {
    const offline = item.error === MAC_OFFLINE
    const Icon = offline ? WifiOff : CircleX
    return (
      <p className={cn('flex items-start gap-1 text-caption', offline ? toneText.warn : toneText.bad)}>
        <Icon aria-hidden="true" strokeWidth={1.75} className="mt-0.5 size-3.5 shrink-0" />
        <span className="min-w-0">{item.error}</span>
      </p>
    )
  }
  const word = item.state === 'done' ? 'Attached'
    : item.state === 'uploading' ? `Uploading ${Math.round(item.progress * 100)}%`
      : 'Preparing'
  return <p className="text-caption text-muted-foreground">{word}</p>
}

/** One file's chip: a thumbnail for an image (an icon otherwise), the name,
 *  where its upload is, a progress bar while it goes, Retry when the error
 *  allows one, and Remove. */
function Chip({ item, onRemove, onRetry }: {
  item: UploadItem
  onRemove: () => void
  onRetry: () => void
}) {
  const going = item.state === 'preparing' || item.state === 'uploading'
  return (
    <li className="relative flex w-max min-w-[11rem] max-w-[15rem] shrink-0 items-center gap-2 overflow-hidden rounded-md bg-card py-1.5 pl-1.5 pr-0.5">
      {item.preview ? (
        <img src={item.preview} alt="" className="size-10 shrink-0 rounded-sm object-cover" />
      ) : (
        <span className="flex size-10 shrink-0 items-center justify-center rounded-sm bg-raised text-muted-foreground">
          <FileText aria-hidden="true" strokeWidth={1.75} className="size-5" />
        </span>
      )}
      <div className="flex min-w-0 flex-1 flex-col">
        <p translate="no" className="truncate font-mono text-caption">{item.name}</p>
        <StateLine item={item} />
      </div>
      {item.state === 'failed' && item.retry && (
        <Button type="button" variant="ghost" size="icon-sm" aria-label={`Retry ${item.name}`} onClick={onRetry}>
          <RotateCw aria-hidden="true" strokeWidth={1.75} />
        </Button>
      )}
      <Button type="button" variant="ghost" size="icon-sm" aria-label={`Remove ${item.name}`} onClick={onRemove}>
        <X aria-hidden="true" strokeWidth={1.75} />
      </Button>
      {going && (
        <div
          role="progressbar"
          aria-label={`Uploading ${item.name}`}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={Math.round(item.progress * 100)}
          className="absolute inset-x-0 bottom-0 h-0.5 bg-border"
        >
          <div className="h-full bg-foreground transition-[width] duration-base" style={{ width: `${item.progress * 100}%` }} />
        </div>
      )}
    </li>
  )
}

/** The upload chips above the message box (spec P5). When an upload lands,
 *  the absolute path the agent wrote it to goes in at the caret, apart from
 *  the words around it by a space; Claude reads it with its Read tool.
 *  Removing a landed chip takes that path out of the text again if it is
 *  still there. Once a message is sent, the chips whose paths went with it
 *  leave.
 *
 *  A landing path never replaces selected text: the selection collapses to
 *  its end first (the owner may have selected the message to copy it). */
export function ComposerAttachments() {
  const { session, text, setText, insertAtCaret, textareaRef, onSent } = useComposer()
  const { items, remove, retry } = useUploads(session.id)

  // The text as last shown is what a send just took (the box is off while
  // a message is on its way, so nothing changes it in between).
  const shown = useRef(text)
  shown.current = text
  useEffect(() => onSent(() => clearSent(session.id, shown.current)), [onSent, session.id])

  useEffect(() => {
    enter(session.id)
    return () => leave(session.id)
  }, [session.id])

  // One path per pass: the next waits for the box to show this one, so its
  // spacing and caret read the text as it now is.
  const landed = items.find((i) => i.state === 'done' && i.path && !i.inserted)
  useEffect(() => {
    if (!landed?.path) return
    if (!markInserted(session.id, landed.id)) return
    const box = textareaRef.current
    const value = box?.value ?? ''
    const at = box ? Math.min(box.selectionEnd ?? value.length, value.length) : value.length
    box?.setSelectionRange(at, at)
    const before = value[at - 1]
    const after = value[at]
    const lead = before !== undefined && !/\s/.test(before) ? ' ' : ''
    const tail = after !== undefined && /\s/.test(after) ? '' : ' '
    insertAtCaret(`${lead}${landed.path}${tail}`)
  }, [landed, insertAtCaret, textareaRef, session.id])

  if (items.length === 0) return null
  return (
    <ul aria-label="Attachments" className="flex gap-2 overflow-x-auto px-1 pb-1 pt-1">
      {items.map((item) => (
        <Chip
          key={item.id}
          item={item}
          onRetry={() => retry(item.id)}
          onRemove={() => {
            if (item.inserted && item.path) {
              const left = withoutPath(text, item.path)
              if (left !== text) setText(left)
            }
            remove(item.id)
          }}
        />
      ))}
    </ul>
  )
}
