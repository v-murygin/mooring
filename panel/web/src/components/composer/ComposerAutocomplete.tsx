import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import { WifiOff } from 'lucide-react'

import { ApiError } from '@/api/client'
import { listCommands, listFiles, type CommandItem, type FileItem } from '@/api/sessions'
import { useComposer } from '@/components/composer/ComposerContext'
import { BUILTIN_COMMANDS, INTERACTIVE_LINE } from '@/lib/builtinCommands'
import { activeToken, applyChoice, loneCommand, type Token } from '@/lib/mentions'
import { cn } from '@/lib/utils'

/** The agent's `/` answer is asked for once per session per minute (spec P4). */
const COMMANDS_TTL_MS = 60_000
/** A typed `@` query waits this long for the next key before it is asked. */
const FILES_DEBOUNCE_MS = 150

const commandCache = new Map<number, { at: number; items: CommandItem[] }>()

type Status = 'loading' | 'ok' | 'offline' | 'noanswer'
type Load<T> = { status: Status; items: T[] }
/** A `files` answer remembers what it answers: only an answer to the query
 *  in the box is shown or accepted. */
type FilesLoad = Load<FileItem> & { q: string | null }

type Option = { value: string; label: string; detail: string | null; dir: boolean }

const STATUS_LINE: Partial<Record<Status, string>> = {
  offline: 'Mac offline',
  noanswer: 'No answer from the Mac',
}

function failed(err: unknown): Status {
  return err instanceof ApiError && err.status === 503 ? 'offline' : 'noanswer'
}

function isSubsequence(query: string, name: string): boolean {
  let i = 0
  for (const ch of name) if (ch === query[i]) i++
  return i === query.length
}

/** Names that start with the query first, then those that hold its letters
 *  in order; case does not matter. */
function rank(options: Option[], query: string): Option[] {
  const q = query.toLowerCase()
  const prefix: Option[] = []
  const rest: Option[] = []
  for (const o of options) {
    const name = o.value.toLowerCase()
    if (name.startsWith(q)) prefix.push(o)
    else if (isSubsequence(q, name)) rest.push(o)
  }
  return [...prefix, ...rest]
}

function commandLine(item: CommandItem): string {
  if (item.description) return item.description
  if (item.source === 'plugin' && item.plugin) return `${item.kind} from the ${item.plugin} plugin`
  return `${item.source} ${item.kind}`
}

/** Built-ins and the agent's commands as one list, by name; where both have a
 *  name, the Mac's own file (a user's override) wins. */
function commandOptions(agent: CommandItem[]): Option[] {
  const byName = new Map<string, Option>()
  for (const c of BUILTIN_COMMANDS) {
    byName.set(c.name, {
      value: c.name, label: `/${c.name}`, detail: c.interactive ? INTERACTIVE_LINE : c.description, dir: false,
    })
  }
  for (const c of agent) {
    byName.set(c.name, { value: c.name, label: `/${c.name}`, detail: commandLine(c), dir: false })
  }
  return [...byName.values()].sort((a, b) => a.value.localeCompare(b.value))
}

/** A path with whitespace is left out: unquoted, Claude Code would read
 *  `@docs/My` of `@docs/My Notes.md`, and the quoting it takes is not known. */
function fileOptions(items: FileItem[]): Option[] {
  return items.filter((f) => !/\s/.test(f.path)).map((f) => {
    const slash = f.path.lastIndexOf('/')
    return {
      value: f.path,
      label: `${f.path.slice(slash + 1)}${f.dir ? '/' : ''}`,
      detail: slash > 0 ? f.path.slice(0, slash + 1) : 'top level',
      dir: f.dir,
    }
  })
}

/** The `/` and `@` suggestions, anchored to the message box (spec P4).
 *
 *  `/` at the very start lists Claude Code's built-ins (always) and the
 *  session's commands and skills from its Mac (agent 0.4.0+, asked once a
 *  minute); `@` at the start or after a space lists files in the session's
 *  folder (agent 0.4.0+, asked 150 ms after the last key, the previous ask
 *  aborted). Up / Down move, Enter or Tab accepts, Esc closes, a tap accepts.
 *  A folder ends in `/` and keeps the list open on its children.
 *
 *  The keys are taken by a native listener on the box, which stops them
 *  before React sees them, so the composer's own keys (a plain Enter is a
 *  newline) never act on a key the list took. The box gets the combobox
 *  attributes the same way; `aria-describedby` stays the composer's.
 *
 *  A send (the button or Cmd+Enter) asks this list first (`commandGate`): a
 *  message that is one `/word` goes only when the word is a command's exact
 *  name; else the list's highlighted command replaces it in the box, or with
 *  no list the send is refused. The list's options and highlight outlive the
 *  blur a tap on Send causes, so that tap still completes. */
export function ComposerAutocomplete() {
  const { session, text, setText, textareaRef, features, offline, commandGate } = useComposer()
  const [caret, setCaret] = useState(0)
  const [focused, setFocused] = useState(false)
  const [dismissed, setDismissed] = useState<string | null>(null)
  const [active, setActive] = useState(0)
  const [commands, setCommands] = useState<Load<CommandItem>>({ status: 'loading', items: [] })
  const [retry, setRetry] = useState(0)
  const [files, setFiles] = useState<FilesLoad>({ status: 'loading', items: [], q: null })
  const pendingCaret = useRef<number | null>(null)
  const listId = useId()
  const optionId = (i: number) => `${listId}-option-${i}`

  // Where the caret is, and whether the box has focus: a list only shows
  // under a focused box.
  useEffect(() => {
    const box = textareaRef.current
    if (!box) return
    const read = () => setCaret(box.selectionStart ?? box.value.length)
    const onFocus = () => { setFocused(true); read() }
    const onBlur = () => setFocused(false)
    setFocused(document.activeElement === box)
    read()
    const reads = ['keyup', 'click', 'select', 'input'] as const
    for (const ev of reads) box.addEventListener(ev, read)
    box.addEventListener('focus', onFocus)
    box.addEventListener('blur', onBlur)
    return () => {
      for (const ev of reads) box.removeEventListener(ev, read)
      box.removeEventListener('focus', onFocus)
      box.removeEventListener('blur', onBlur)
    }
  }, [textareaRef])

  // An accepted choice puts the caret after itself, once the box shows it.
  useLayoutEffect(() => {
    const box = textareaRef.current
    if (pendingCaret.current === null || !box) return
    box.setSelectionRange(pendingCaret.current, pendingCaret.current)
    pendingCaret.current = null
  }, [text, textareaRef])
  // After every layout effect (the composer's own caret move included).
  useEffect(() => {
    const box = textareaRef.current
    if (box) setCaret(box.selectionStart ?? box.value.length)
  }, [text, textareaRef])

  const token = activeToken(text, caret)
  const key = token ? `${token.kind}${token.start}` : null
  if (dismissed !== null && dismissed !== key) setDismissed(null)
  // The token the list is for, focused or not; it shows only under a focused box.
  const listed: Token | null = token !== null && dismissed !== key
    && (token.kind === '/' || features) ? token : null
  const shown = focused ? listed : null
  const open = shown !== null
  const kind = shown?.kind ?? null
  const query = shown?.query ?? ''

  // A message that is one `/word` asks too, focused or not: its send needs the names.
  const askCommands = features && (kind === '/' || loneCommand(text) !== null)
  useEffect(() => {
    if (!askCommands) return
    if (offline) {
      setCommands({ status: 'offline', items: [] })
      return
    }
    const hit = commandCache.get(session.id)
    if (hit && Date.now() - hit.at < COMMANDS_TTL_MS) {
      setCommands({ status: 'ok', items: hit.items })
      return
    }
    let live = true
    setCommands((c) => ({ status: 'loading', items: c.items }))
    listCommands(session.id).then(
      (items) => {
        commandCache.set(session.id, { at: Date.now(), items })
        if (live) setCommands({ status: 'ok', items })
      },
      (err: unknown) => { if (live) setCommands({ status: failed(err), items: [] }) },
    )
    return () => { live = false }
  }, [askCommands, offline, session.id, retry])

  const fileQuery = kind === '@' ? query : null
  useEffect(() => {
    if (fileQuery === null) return
    if (offline) {
      setFiles({ status: 'offline', items: [], q: fileQuery })
      return
    }
    const ctl = new AbortController()
    const timer = window.setTimeout(() => {
      listFiles(session.id, fileQuery, ctl.signal).then(
        (items) => { if (!ctl.signal.aborted) setFiles({ status: 'ok', items, q: fileQuery }) },
        (err: unknown) => { if (!ctl.signal.aborted) setFiles({ status: failed(err), items: [], q: fileQuery }) },
      )
    }, FILES_DEBOUNCE_MS)
    return () => {
      window.clearTimeout(timer)
      ctl.abort()
    }
  }, [fileQuery, offline, session.id])

  // Until the answer to the query in the box arrives, the one in hand is
  // another query's: nothing of it shows, and the list says Loading...
  const listKind = listed?.kind ?? null
  const listQuery = listed?.query ?? ''
  const filesFresh = listKind === '@' && files.q === listQuery
  const commandList = commandOptions(features ? commands.items : [])
  const options = listKind === '/'
    ? rank(commandList, listQuery)
    : filesFresh ? fileOptions(files.items) : []
  const load = listKind === '/' ? (features ? commands.status : 'ok') : filesFresh ? files.status : 'loading'
  const index = options.length ? Math.min(active, options.length - 1) : -1

  useEffect(() => { setActive(0) }, [listKind, listQuery])

  const line = load === 'loading'
    ? (options.length ? null : 'Loading...')
    : STATUS_LINE[load] ?? (options.length ? null : 'No matches')

  function accept(option: Option, at: Token) {
    const box = textareaRef.current
    const next = applyChoice(text, at, option.value, option.dir)
    if (next.text === text) box?.setSelectionRange(next.caret, next.caret)
    else pendingCaret.current = next.caret
    setText(next.text)
    setCaret(next.caret)
  }

  // The latest of everything the key listener and the send gate read.
  const known = new Set(commandList.map((o) => o.value))
  const status = commands.status
  const latest = useRef({ options, index, token: shown, listed, known, status, accept, close: () => {} })
  latest.current = { options, index, token: shown, listed, known, status, accept, close: () => setDismissed(key) }

  useEffect(() => commandGate((message) => {
    const name = loneCommand(message)
    const s = latest.current
    if (name === null || s.known.has(name)) return 'send'
    // Until the list has answered, an unknown word may be a skill: say so, and ask again.
    if (features && s.status !== 'ok') {
      if (s.status !== 'loading') setRetry((n) => n + 1)
      return 'loading'
    }
    if (s.listed?.kind !== '/' || s.options.length === 0) return 'refused'
    s.accept(s.options[s.index], s.listed)
    textareaRef.current?.focus()
    return 'completed'
  }), [commandGate, textareaRef, features])

  useEffect(() => {
    const box = textareaRef.current
    if (!box) return
    const take = (e: KeyboardEvent) => {
      e.preventDefault()
      e.stopPropagation()
    }
    const onKey = (e: KeyboardEvent) => {
      const s = latest.current
      // Safari ends a composition before the Enter that commits it, which
      // then says keyCode 229.
      if (!s.token || e.isComposing || e.keyCode === 229) return
      if (e.key === 'Escape') {
        take(e)
        s.close()
        return
      }
      if (s.options.length === 0) return
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        take(e)
        const step = e.key === 'ArrowDown' ? 1 : -1
        setActive((s.index + step + s.options.length) % s.options.length)
      } else if ((e.key === 'Enter' || e.key === 'Tab')
        && !e.shiftKey && !e.metaKey && !e.ctrlKey && !e.altKey) {
        take(e)
        s.accept(s.options[s.index], s.token)
      }
    }
    box.addEventListener('keydown', onKey)
    return () => box.removeEventListener('keydown', onKey)
  }, [textareaRef])

  // The combobox attributes, on the box the composer owns.
  useEffect(() => {
    const box = textareaRef.current
    if (!box) return
    box.setAttribute('role', 'combobox')
    box.setAttribute('aria-autocomplete', 'list')
    return () => {
      for (const name of ['role', 'aria-autocomplete', 'aria-expanded', 'aria-controls', 'aria-activedescendant']) {
        box.removeAttribute(name)
      }
    }
  }, [textareaRef])
  const activeId = open && index >= 0 ? optionId(index) : null
  useEffect(() => {
    const box = textareaRef.current
    if (!box) return
    box.setAttribute('aria-expanded', String(open))
    if (open) box.setAttribute('aria-controls', listId)
    else box.removeAttribute('aria-controls')
    if (activeId) {
      box.setAttribute('aria-activedescendant', activeId)
      document.getElementById(activeId)?.scrollIntoView({ block: 'nearest' })
    } else {
      box.removeAttribute('aria-activedescendant')
    }
  }, [open, activeId, listId, textareaRef])

  if (!shown) return null
  return (
    <div className="absolute inset-x-0 bottom-full z-30 mb-2 flex max-h-[min(24rem,45dvh)] flex-col overflow-hidden rounded-xl border border-border bg-raised p-1.5 shadow-float animate-fade-in">
      {/* Both stay mounted while the list is open: `aria-controls` names
          the listbox, empty or not, and a status line that is there before
          its words is the one a screen reader announces. */}
      <ul
        id={listId}
        role="listbox"
        aria-label={shown.kind === '/' ? 'Commands' : 'Files'}
        className="min-h-0 overflow-y-auto overscroll-contain"
      >
        {options.map((o, i) => (
          <li
            key={o.value}
            id={optionId(i)}
            role="option"
            aria-selected={i === index}
            className={cn(
              'flex min-h-11 cursor-pointer flex-col justify-center rounded-md px-2.5 py-1.5 hover:bg-card',
              i === index && 'bg-card',
            )}
            // The box keeps the focus (and the keyboard stays up on a phone).
            onMouseDown={(e) => e.preventDefault()}
            onClick={() => accept(o, shown)}
          >
            <span translate="no" className="truncate font-mono text-meta">{o.label}</span>
            {o.detail && <span className="truncate text-caption text-muted-foreground">{o.detail}</span>}
          </li>
        ))}
      </ul>
      <p
        role="status"
        className="flex items-center gap-1.5 px-2.5 py-2 text-caption text-muted-foreground empty:hidden"
      >
        {line && load === 'offline' && <WifiOff aria-hidden="true" strokeWidth={1.75} className="size-3.5 shrink-0" />}
        {line}
      </p>
    </div>
  )
}
