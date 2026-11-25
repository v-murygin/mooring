import { createContext } from 'react'

/** The session's conversation and what "Fork from here" does with a prompt's uuid; null
 *  where nothing can be forked. A prompt of another conversation (an older main file
 *  after `/clear`) gets no Fork key. */
export const ForkAtContext = createContext<{ conversation: string; fork: (uuid: string) => void } | null>(null)
