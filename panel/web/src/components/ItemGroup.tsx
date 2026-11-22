// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/ItemGroup.tsx (MIT)
// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/Item.tsx (MIT)

import { useEffect, useId, useRef, useState, type ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { Check, ChevronRight, Copy } from 'lucide-react'

import { copyText } from '@/lib/clipboard'
import { cn } from '@/lib/utils'
import { toneText } from '@/lib/tone'

/** A grouped list: Happy's settings card. An optional title over one rounded
 *  `card`, rows separated by hairlines, an optional footer under it.
 *
 *  A string title is the group's `h2`, and names the `section`; a node title is
 *  rendered as given (pass your own heading when the level must differ). The
 *  title is `meta` 500 in the muted colour, sentence case - Happy writes it in
 *  capitals; the panel keeps its no-all-caps rule.
 *
 *  Children are `Item`s, or anything that renders `Item`s (a fragment, a
 *  mapped array, a component returning several): the dividers are drawn by
 *  each row from its own position in the list, so nothing here inspects its
 *  children. */
export function ItemGroup({ title, footer, className, children }: {
  title?: ReactNode
  footer?: ReactNode
  className?: string
  children: ReactNode
}) {
  const titleId = useId()
  return (
    <section aria-labelledby={title ? titleId : undefined} className={cn('flex flex-col gap-1.5', className)}>
      {title && (
        <div id={titleId} className="px-4">
          {typeof title === 'string' ? (
            <h2 className="text-meta font-medium text-muted-foreground text-balance">{title}</h2>
          ) : (
            title
          )}
        </div>
      )}
      <ul className="overflow-hidden rounded-lg bg-card">{children}</ul>
      {footer && <div className="px-4 text-meta text-muted-foreground text-pretty">{footer}</div>}
    </section>
  )
}

type ItemProps = {
  title: ReactNode
  subtitle?: ReactNode
  detail?: ReactNode
  icon?: ReactNode
  right?: ReactNode
  to?: string
  onClick?: () => void
  chevron?: boolean
  destructive?: boolean
  selected?: boolean
  copy?: string
  disabled?: boolean
  'aria-label'?: string
  'aria-pressed'?: boolean
}

/** One row of an `ItemGroup`: Happy's settings row.
 *
 *  An optional 28px icon tile, the title (`body`; 500 when the row is a link),
 *  up to two lines of muted subtitle, then on the right a muted `detail`, any
 *  `right` node, a `Check` when `selected` and a chevron when asked for.
 *
 *  It is a `Link` with `to`, a `button` with `onClick`, and a plain row
 *  otherwise. A link or a button is named by `aria-label` when given, else by
 *  its title alone (`aria-labelledby`) - the subtitle and detail describe it
 *  and do not rename it, so a test or a reader finds "Machines" and not
 *  "Machines 2 online". `disabled` greys the row and, for a link, renders it as
 *  a plain row - a disabled link is not a thing.
 *
 *  `copy` adds a copy button for that value at the row's end, beside the row
 *  and never inside it (a button in a button is not a button). `selected` is
 *  drawn only: a toggle row says it to a reader with `aria-pressed`.
 *
 *  The hairline above every row but the first starts at the text column (past
 *  the icon tile when there is one) and runs to the card's edge. */
export function Item({
  title, subtitle, detail, icon, right, to, onClick, chevron = false, destructive = false,
  selected = false, copy, disabled = false, 'aria-label': ariaLabel, 'aria-pressed': ariaPressed,
}: ItemProps) {
  const titleId = useId()
  const subtitleId = useId()
  const isLink = to !== undefined && !disabled
  const interactive = isLink || onClick !== undefined
  const naming = interactive
    ? {
        'aria-label': ariaLabel,
        'aria-labelledby': ariaLabel ? undefined : titleId,
        'aria-describedby': subtitle ? subtitleId : undefined,
      }
    : {}

  const body = (
    <>
      {icon && (
        <span className="mr-3 flex size-7 shrink-0 items-center justify-center rounded-md bg-well text-foreground [&_svg]:size-4">
          {icon}
        </span>
      )}
      <span className="flex min-w-0 flex-1 flex-col py-2.5">
        <span
          id={titleId}
          className={cn(
            'text-body text-balance',
            isLink && 'font-medium',
            destructive ? toneText.bad : 'text-foreground',
          )}
        >
          {title}
        </span>
        {subtitle && (
          <span id={subtitleId} className="line-clamp-2 text-meta text-muted-foreground">
            {subtitle}
          </span>
        )}
      </span>
      {(detail || right || selected || chevron) && (
        <span className="ml-3 flex min-w-0 max-w-[55%] shrink-0 items-center gap-2">
          {detail && <span className="num min-w-0 truncate text-meta text-muted-foreground">{detail}</span>}
          {right}
          {selected && <Check aria-hidden="true" strokeWidth={2} className="size-4 shrink-0 text-foreground" />}
          {chevron && <ChevronRight aria-hidden="true" strokeWidth={1.75} className="size-4 shrink-0 text-subtle" />}
        </span>
      )}
    </>
  )

  const row = cn(
    'flex min-h-11 min-w-0 flex-1 items-center pl-4 text-left coarse:min-h-12',
    copy ? 'pr-2' : 'pr-4',
    interactive && 'transition-colors duration-[80ms] hover:bg-well/50 active:bg-well focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring',
    disabled && 'pointer-events-none opacity-50',
  )

  return (
    <li className="group/item relative flex items-center">
      <span
        aria-hidden="true"
        data-divider=""
        className={cn(
          'pointer-events-none absolute right-0 top-0 h-px bg-border group-first/item:hidden',
          icon ? 'left-14' : 'left-4',
        )}
      />
      {isLink ? (
        <Link to={to} className={row} {...naming}>
          {body}
        </Link>
      ) : onClick ? (
        <button
          type="button"
          onClick={onClick}
          disabled={disabled}
          aria-pressed={ariaPressed}
          className={row}
          {...naming}
        >
          {body}
        </button>
      ) : (
        <div className={row}>{body}</div>
      )}
      {copy !== undefined && <CopyValue value={copy} name={typeof title === 'string' ? title : ariaLabel ?? 'value'} />}
    </li>
  )
}

/** The row's copy button. The clipboard promise is awaited, as `CopyLine`
 *  does: a refused write must not look like a copied one. */
function CopyValue({ value, name }: { value: string; name: string }) {
  const [state, setState] = useState<'ready' | 'copied' | 'refused'>('ready')
  const revert = useRef<number | undefined>(undefined)
  useEffect(() => () => window.clearTimeout(revert.current), [])

  async function copy() {
    window.clearTimeout(revert.current)
    if (await copyText(value)) {
      setState('copied')
      revert.current = window.setTimeout(() => setState('ready'), 1500)
    } else {
      setState('refused')
    }
  }

  return (
    <span className="mr-2 flex shrink-0 items-center">
      <button
        type="button"
        aria-label={`Copy ${name}`}
        onClick={copy}
        className="inline-flex size-8 items-center justify-center rounded-full text-muted-foreground transition-opacity duration-[80ms] hover:bg-well hover:text-foreground active:opacity-70 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring coarse:size-11"
      >
        {state === 'copied'
          ? <Check aria-hidden="true" strokeWidth={1.75} className="size-4" />
          : <Copy aria-hidden="true" strokeWidth={1.75} className="size-4" />}
      </button>
      {/* "Copied" is for a reader only - the icon says it to the eye. A
          refusal is drawn, and stays until the next press: the owner must not
          paste the previous thing into a shell. */}
      <span role="status" className={state === 'refused' ? cn('text-meta', toneText.warn) : 'sr-only'}>
        {state === 'copied' ? 'Copied' : state === 'refused' ? 'Not copied' : ''}
      </span>
    </span>
  )
}
