/** The word, alone.
 *
 *  No spinner and no skeleton. The panel's loading states are one honest line;
 *  a shimmer would promise a shape nobody knows yet, and a spinner would be the
 *  only continuous motion in the app - on screens that poll, decorating the
 *  least important moment.
 *
 *  `aria-live` is the whole finding: there is none anywhere in the panel today,
 *  so a screen-reader user gets silence between the request and the data.
 *
 *  `what` is rendered verbatim, so it is sentence case and the default is too:
 *  a lowercase word here reads as a typo next to the capitalised phrases the
 *  screens pass, and the component cannot capitalise for the caller without
 *  mangling any name that is deliberately lowercase. */
export function Loading({ what = 'Loading', level = 'page' }: {
  what?: string
  level?: 'page' | 'block'
}) {
  return (
    <p
      role="status"
      aria-live="polite"
      className={
        level === 'page'
          ? 'p-4 text-body text-muted-foreground'
          : 'text-meta text-muted-foreground'
      }
    >
      {what}…
    </p>
  )
}
