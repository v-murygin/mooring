import { useMemo, useState, type ReactNode } from 'react'

import { ShellContext } from '@/components/useShell'

/** Holds the shell's state (`useShell.ts`): whether the 768+ sidebar is shown.
 *  The context and its hook live in their own file, so this one exports only
 *  a component. */
export function ShellProvider({ children }: { children: ReactNode }) {
  const [sidebarOpen, setSidebarOpen] = useState(true)
  const value = useMemo(() => ({ sidebarOpen, setSidebarOpen }), [sidebarOpen])
  return <ShellContext.Provider value={value}>{children}</ShellContext.Provider>
}
