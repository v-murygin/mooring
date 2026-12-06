import { createContext } from 'react'

/** What "Fork from here" does with a prompt's `fork_at`; null where nothing can be forked.
 *  The agent sets `fork_at` only on the prompts a fork can start from, so a prompt without
 *  one gets no Fork key. */
export const ForkAtContext = createContext<{ fork: (at: string) => void } | null>(null)
