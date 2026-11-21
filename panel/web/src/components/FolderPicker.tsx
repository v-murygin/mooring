import { useEffect, useState } from 'react'

import { ApiError } from '@/api/client'
import { listFolders } from '@/api/machines'
import { Loading } from '@/components/Loading'
import { Notice } from '@/components/Notice'
import { EmptyState } from '@/components/EmptyState'
import { Button } from '@/components/ui/button'

type Entry = { name: string; git: boolean }

/** The level above `path`, or null at the top (`~` or `/`). */
function parentOf(path: string): string | null {
  if (path === '~' || path === '/') return null
  const cut = path.lastIndexOf('/')
  if (cut < 0) return null
  return cut === 0 ? '/' : path.slice(0, cut)
}

const join = (path: string, name: string) => (path.endsWith('/') ? path + name : `${path}/${name}`)

function failure(err: unknown): string {
  // core answers 504 when the machine's agent does not return the listing in time.
  if (err instanceof ApiError && err.status === 504) return 'The machine did not answer in 15 s'
  return err instanceof Error ? err.message : 'Could not list the folder'
}

/** One `listFolders` call per level, starting at `start`. Entering a folder
 *  lists it; "Use this folder" hands the folder being shown to `onPick`. */
export function FolderPicker({ machineId, start, onPick }: {
  machineId: number
  start: string
  onPick: (path: string) => void
}) {
  const [path, setPath] = useState(start)
  const [entries, setEntries] = useState<Entry[] | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let current = true
    setEntries(null)
    setError(null)
    listFolders(machineId, path).then(
      (data) => { if (current) setEntries(data.entries) },
      (err) => { if (current) setError(failure(err)) },
    )
    return () => { current = false }
  }, [machineId, path])

  const up = parentOf(path)
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <Button variant="outline" size="sm" type="button" disabled={up === null}
          onClick={() => up !== null && setPath(up)}>
          Up
        </Button>
        <span className="machine min-w-0 break-words text-body">{path}</span>
      </div>
      {error && <Notice>{error}</Notice>}
      {!error && entries === null && <Loading what="Listing" level="block" />}
      {entries !== null && entries.length === 0 && <EmptyState>Nothing in this folder.</EmptyState>}
      {entries !== null && entries.length > 0 && (
        <ul className="space-y-1">
          {entries.map((entry) => (
            <li key={entry.name}>
              <Button variant="ghost" size="sm" type="button" className="w-full justify-between"
                onClick={() => setPath(join(path, entry.name))}>
                <span className="machine">{entry.name}</span>
                {entry.git && <span className="text-eyebrow text-muted-foreground">git</span>}
              </Button>
            </li>
          ))}
        </ul>
      )}
      <Button size="sm" type="button" onClick={() => onPick(path)}>Use this folder</Button>
    </div>
  )
}
