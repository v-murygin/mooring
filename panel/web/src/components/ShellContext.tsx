import { createContext, useContext, useMemo, useState, type ReactNode } from 'react'

export type Shell = {
  /** The 768+ sidebar is drawn. Below 768 there is no sidebar and this is moot. */
  sidebarOpen: boolean
  setSidebarOpen: (open: boolean) => void
}

/** The shell's one piece of state: whether the sidebar is shown. In memory
 *  only - no storage key - so a reload always brings the sidebar back.
 *
 *  The default is "open, and the setter does nothing", so a screen rendered
 *  without the provider (every route test) behaves exactly as it does beside
 *  an open sidebar. */
export const ShellContext = createContext<Shell>({ sidebarOpen: true, setSidebarOpen: () => {} })

export function ShellProvider({ children }: { children: ReactNode }) {
  const [sidebarOpen, setSidebarOpen] = useState(true)
  const value = useMemo(() => ({ sidebarOpen, setSidebarOpen }), [sidebarOpen])
  return <ShellContext.Provider value={value}>{children}</ShellContext.Provider>
}

export function useShell(): Shell {
  return useContext(ShellContext)
}
