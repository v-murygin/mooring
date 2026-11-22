import { useEffect, useRef } from 'react'
import { Paperclip } from 'lucide-react'

import { useComposer } from '@/components/composer/ComposerContext'
import { Button } from '@/components/ui/button'
import { MAX_FILES, useUploads } from '@/lib/useUploads'

/** The file picker's filter (spec P5). */
export const ACCEPT = 'image/*,.pdf,.txt,.md,.log,.json,.csv,.yaml,.yml,.diff,.patch'

const TOO_MANY = `At most ${MAX_FILES} files go with one message`

/** A pasted image has no name of its own (or a generic one): it is named
 *  for the moment it was pasted, with its type's extension, so the agent
 *  keeps it (F7 refuses a name without an allowlisted extension). */
function pastedName(file: File, at: number, i: number): File {
  const ext = file.type === 'image/jpeg' ? 'jpg' : file.type.split('/')[1]?.split('+')[0] || 'png'
  return new File([file], `paste-${at}${i ? `-${i}` : ''}.${ext}`, { type: file.type })
}

/** Left of the composer's primary button: Attach (spec P5). It opens the
 *  file picker; on a desktop an image pasted into the box or a file dropped
 *  on the composer goes the same way. Each file becomes a chip
 *  (ComposerAttachments) and starts uploading at once.
 *
 *  Only for the writer of a live platform or local session on an agent
 *  0.4.0+ (`features`); off while the Mac is offline. */
export function ComposerTools() {
  const { session, features, writer, offline, textareaRef, note } = useComposer()
  const { items, add } = useUploads(session.id)
  const input = useRef<HTMLInputElement>(null)
  const enabled = features && writer && session.origin !== 'external' && session.state !== 'ended'

  // The latest of each, for the native listeners below.
  const take = useRef<(files: File[]) => void>(() => {})
  take.current = (files: File[]) => {
    const room = MAX_FILES - items.length
    if (files.length > room) note(TOO_MANY)
    if (room > 0) add(files.slice(0, room))
  }

  useEffect(() => {
    const box = textareaRef.current
    const card = box?.parentElement
    if (!enabled || !box || !card) return
    const onPaste = (e: ClipboardEvent) => {
      const files = [...(e.clipboardData?.files ?? [])].filter((f) => f.type.startsWith('image/'))
      if (files.length === 0) return
      // Cells from a spreadsheet or text from a word processor bring a
      // picture of themselves along: with text on the clipboard, the paste
      // is text. "Copy image" carries none; a file copied in Finder carries
      // its own name as the text, and pastes as the file.
      if (e.clipboardData?.types.includes('text/plain')) {
        const words = e.clipboardData.getData('text/plain').trim()
        if (!files.some((f) => f.name === words)) return
      }
      e.preventDefault()
      const at = Date.now()
      take.current(files.map((f, i) => pastedName(f, at, i)))
    }
    const onDragOver = (e: DragEvent) => {
      if (!e.dataTransfer?.types.includes('Files')) return
      e.preventDefault()
      e.dataTransfer.dropEffect = 'copy'
    }
    const onDrop = (e: DragEvent) => {
      const files = [...(e.dataTransfer?.files ?? [])]
      if (files.length === 0) return
      e.preventDefault()
      take.current(files)
    }
    box.addEventListener('paste', onPaste)
    card.addEventListener('dragover', onDragOver)
    card.addEventListener('drop', onDrop)
    return () => {
      box.removeEventListener('paste', onPaste)
      card.removeEventListener('dragover', onDragOver)
      card.removeEventListener('drop', onDrop)
    }
  }, [enabled, textareaRef])

  if (!enabled) return null
  return (
    <>
      <input
        ref={input}
        type="file"
        multiple
        accept={ACCEPT}
        className="hidden"
        tabIndex={-1}
        aria-hidden="true"
        data-testid="attach-input"
        onChange={(e) => {
          const files = [...(e.target.files ?? [])]
          // Cleared, so picking the same file again is a change again.
          e.target.value = ''
          if (files.length) take.current(files)
        }}
      />
      <Button
        type="button"
        variant="ghost"
        size="icon"
        aria-label="Attach"
        className="size-9 shrink-0 rounded-full text-muted-foreground hover:bg-card coarse:size-11"
        disabled={offline}
        onClick={() => input.current?.click()}
      >
        <Paperclip aria-hidden="true" strokeWidth={1.75} />
      </Button>
    </>
  )
}
