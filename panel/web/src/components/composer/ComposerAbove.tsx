/** Above the dock's status row: the todo bar (spec P3), and the context
 *  gauge when `gauge` - there is no composer action row to carry it, because
 *  this tab is not the writer or the session is external (the writer's gauge
 *  sits in ComposerChips). It renders outside a composer too (the external
 *  session's dock area), so it reads only `useLiveFacts()`, never
 *  `useComposer()`. Stub until F11 fills it: it renders nothing. */
export function ComposerAbove(_props: { gauge: boolean }) {
  return null
}
