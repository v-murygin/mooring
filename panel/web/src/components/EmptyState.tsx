import type * as React from 'react'

/** Nothing is here, and that is not a failure.
 *
 *  It never takes a tone: an empty result must not be able to look like an
 *  error, which is the rule Board.tsx and Findings.tsx both state in comments -
 *  "nothing waiting on you" is the panel's most dangerous screen if a refusal
 *  can produce the same drawing. It is also visibly not a row and not a form:
 *  centred, quiet, and no dash. Nine copies of one class string used to serve
 *  both "nothing is here" and "do something here".
 *
 *  The border is not decoration. `bg-well` over `--ground` is a 1.13:1 step in
 *  light, so at any weaker fill the block simply was not there in the light
 *  theme while it was obvious in dark - across twelve call sites, four of them
 *  the empty Board columns. Full fill plus a plain 1px border reads in both. */
export function EmptyState({ children }: { children: React.ReactNode }) {
  return (
    <p className="rounded-md border border-border bg-well px-3 py-6 text-center text-meta text-muted-foreground">
      {children}
    </p>
  )
}
