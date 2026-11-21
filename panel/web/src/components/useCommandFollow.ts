import { useCallback, useState } from 'react'

import { commandOutcomeText, waitForCommand } from '@/api/sessions'

function failure(err: unknown): string {
  return err instanceof Error && err.message ? err.message : 'core did not answer'
}

/** A session command (Stop, Resume) and its follow-up: it waits for the
 *  machine to answer, so an expired or failed one is said, not hidden (spec 7:
 *  an expired stop says the machine is unreachable). `busy` is "Stopping..." /
 *  "Resuming..." while it waits; `outcome` is what went wrong, or null. The
 *  screen is refreshed once the wait ends, whatever it ended with. */
export function useCommandFollow(machineName: string, onChanged: () => void) {
  const [busy, setBusy] = useState<string | null>(null)
  const [outcome, setOutcome] = useState<string | null>(null)

  const follow = useCallback(async (verb: string, start: () => Promise<{ command_id: string }>) => {
    setOutcome(null)
    setBusy(`${verb}...`)
    try {
      const { command_id } = await start()
      const status = await waitForCommand(command_id)
      const text = commandOutcomeText(machineName, status)
      if (text) setOutcome(text)
      else if (status.status !== 'done') {
        setOutcome(`${machineName} has not confirmed it yet`)
      }
    } catch (err) {
      setOutcome(failure(err))
    } finally {
      setBusy(null)
      onChanged()
    }
  }, [machineName, onChanged])

  return { busy, outcome, follow }
}

export type CommandFollow = ReturnType<typeof useCommandFollow>
