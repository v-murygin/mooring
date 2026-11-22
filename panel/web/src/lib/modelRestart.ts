import { useSyncExternalStore } from 'react'

import {
  commandOutcomeText, getSession, resumeSession, stopSession, waitForCommand, type ResumeBody,
} from '@/api/sessions'

/** A model or effort change (spec P2, spike S2): stop the session, wait for
 *  its row to end, resume the same conversation with the new values.
 *
 *  Its state lives here, per session, and not in the chip that started it:
 *  the row ends partway through, and the Session frame then swaps the
 *  composer (and the chip) for the ended dock. The frame reads this store to
 *  say the restart under its header, to keep the ended dock's Resume from
 *  starting a second one, and to say how it ended - a refused resume
 *  included, in core's words.
 *
 *  - `busy`: "Restarting on <model>..." while it runs, else null.
 *  - `model`: the model it restarts on, while it runs.
 *  - `step`: `stopping`, then `resuming` once the row has ended; the frame
 *    refreshes its detail on every step, so the dock follows at once.
 *  - `outcome`: what went wrong, until the next restart or `clearRestart`. */
export type ModelRestart = {
  busy: string | null
  model: string | null
  step: 'stopping' | 'resuming' | null
  outcome: string | null
}

const IDLE: ModelRestart = { busy: null, model: null, step: null, outcome: null }

/** After a stop is done, the pane's exit still has to reach core before the
 *  row is `ended` and a resume is taken. */
const END_POLL_MS = 1000
const END_WAIT_MS = 30_000

const states = new Map<number, ModelRestart>()
const listeners = new Set<() => void>()

function set(id: number, next: ModelRestart) {
  if (next === IDLE) states.delete(id)
  else states.set(id, next)
  for (const cb of [...listeners]) cb()
}

const subscribe = (cb: () => void) => {
  listeners.add(cb)
  return () => { listeners.delete(cb) }
}

export function useModelRestart(id: number): ModelRestart {
  return useSyncExternalStore(subscribe, () => states.get(id) ?? IDLE, () => IDLE)
}

/** Forgets a finished restart's outcome (the Session frame, as it goes); a
 *  running one is left alone. */
export function clearRestart(id: number): void {
  if (states.get(id)?.busy === null) set(id, IDLE)
}

const failure = (err: unknown) => (err instanceof Error && err.message ? err.message : 'core did not answer')

/** Runs one restart; a second for the same session while one runs is ignored.
 *  Answers once core has taken the resume (or it failed) - from there the
 *  session starts as any resume does, on screen. */
export async function restartSession(id: number, machine: string, body: ResumeBody & { model: string }): Promise<void> {
  if (states.get(id)?.busy) return
  const running = { busy: `Restarting on ${body.model}...`, model: body.model, outcome: null }
  set(id, { ...running, step: 'stopping' })
  const end = (outcome: string | null) => set(id, outcome === null ? IDLE : { ...IDLE, outcome })
  try {
    const stopped = await waitForCommand((await stopSession(id)).command_id)
    if (stopped.status !== 'done') {
      end(commandOutcomeText(machine, stopped) ?? `${machine} has not confirmed the stop yet`)
      return
    }
    const deadline = Date.now() + END_WAIT_MS
    while ((await getSession(id)).session.state !== 'ended') {
      if (Date.now() >= deadline) {
        end('Stopped, but the session has not ended yet - resume it once it has')
        return
      }
      await new Promise((resolve) => setTimeout(resolve, END_POLL_MS))
    }
    set(id, { ...running, step: 'resuming' })
    await resumeSession(id, body)
    end(null)
  } catch (err) {
    end(failure(err))
  }
}
