import { useState } from 'react'

import { Field } from '@/components/Field'
import { Button } from '@/components/ui/button'
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'

/** The one confirmation shape in this panel.
 *
 *  `typed` turns it into the stronger kind: the confirm button stays disabled
 *  until the owner types that exact string. It is not a second pattern - it is
 *  this one with a gate - because two confirmation dialogs in one panel is how
 *  a reader stops reading either of them.
 *
 *  WHAT A TYPED CONFIRMATION IS FOR, and it is worth being honest about: it
 *  catches a misclick. It is not a security control - whoever is past Cloudflare
 *  Access can type a session id as easily as they can click. This only makes
 *  sure that the click was meant.
 *
 *  `destructive` is the OTHER question, and it is separate on purpose. A typed
 *  challenge asks "did you mean this click"; `destructive` says "this cannot be
 *  taken back". The two do not line up: an irreversible press (stopping a
 *  session, say) need not ask for anything to be typed, and inferring severity
 *  from `typed` would make it the quietest button in its own dialog. Each call
 *  site states it. */
export function Confirm({
  title, detail, confirmLabel = 'Accept', typed, destructive, onConfirm, onCancel,
}: {
  title: string
  detail: string
  confirmLabel?: string
  typed?: string
  destructive?: boolean
  onConfirm: () => void
  onCancel: () => void
}) {
  const [answer, setAnswer] = useState('')
  const armed = typed === undefined || answer.trim() === typed
  /* The default is the old inference, not `false`: a call site that says nothing
     keeps exactly the button it had before the prop existed, so adding it
     changes no dialog until its owner opts in. */
  const loud = destructive ?? typed !== undefined
  /* The keyboard follows the value being asked for. A typed id is digits (a
     session id, say), and raising an alphabetic, autocapitalising keyboard for
     digits the owner just read off the screen is the second half of one action
     disagreeing with the first. Derived rather than hardcoded because `typed` is
     a string: a word challenge gets a word keyboard, and `pattern` never refuses
     the only answer the button will accept. */
  const digits = typed !== undefined && /^\d+$/.test(typed)

  return (
    <Dialog open onOpenChange={(open) => { if (!open) onCancel() }}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          {/* The payload, not "are you sure": what this actually does is the
              only thing that makes a confirmation worth a click. `break-words`
              because a detail line names a folder path often enough. */}
          <DialogDescription className="whitespace-pre-wrap break-words">
            {detail}
          </DialogDescription>
        </DialogHeader>
        {/* A form, so Enter confirms. The field is autoFocused precisely so the
            owner can type the id straight away, and until this the one key a
            keyboard reaches for at the end of typing did nothing at all. The
            same form wraps the untyped shape too, rather than a second footer
            written twice: with no field in it, the submit is the click. */}
        <form
          onSubmit={(e) => {
            e.preventDefault()
            if (armed) onConfirm()
          }}
          className="space-y-4"
        >
          {typed !== undefined && (
            <Field label={`Type ${typed} to confirm`}>
              {/* `machine` because the answer is a machine value by definition -
                  it has to match `typed` character for character, and the type
                  split says those are mono. */}
              <Input
                value={answer}
                autoFocus
                autoComplete="off"
                autoCapitalize="off"
                spellCheck={false}
                inputMode={digits ? 'numeric' : 'text'}
                pattern={digits ? '[0-9]*' : undefined}
                className="machine"
                onChange={(e) => setAnswer(e.target.value)}
              />
            </Field>
          )}
          <DialogFooter>
            {/* Loud when the action cannot be undone, which is what `destructive`
                is asked to state - not when a challenge happens to be typed.
                `destructiveSolid` is the one filled red in the panel, and this
                is its only caller. */}
            <Button variant="ghost" type="button" onClick={onCancel}>Cancel</Button>
            <Button
              type="submit"
              variant={loud ? 'destructiveSolid' : 'default'}
              disabled={!armed}
            >
              {confirmLabel}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
