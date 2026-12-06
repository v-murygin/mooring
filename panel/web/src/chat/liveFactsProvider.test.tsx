import { afterEach, describe, expect, it } from 'vitest'
import { act, cleanup, render, screen } from '@testing-library/react'

import { deriveLive, LiveFactsProvider, useLiveFacts, usePublishLiveFacts } from './derive'
import { ItemStore } from './items'

afterEach(cleanup)

let reads = 0
function Reader() {
  const { requests } = useLiveFacts()
  reads += 1
  return <p>{'requests: ' + Object.keys(requests).join(',')}</p>
}

let publishNow: (store: ItemStore) => void = () => {}
function Publisher() {
  const publish = usePublishLiveFacts()
  publishNow = (store) => publish(deriveLive(store, null))
  return null
}

describe('LiveFactsProvider requests', () => {
  it('an equal set of requests re-renders no reader, a changed one does', () => {
    const store = new ItemStore()
    store.apply([{ op: 'started', id: 't1', kind: 'tool', request_id: 'r1' }])
    render(<LiveFactsProvider><Publisher /><Reader /></LiveFactsProvider>)
    act(() => publishNow(store))
    expect(screen.getByText('requests: r1')).toBeInTheDocument()
    const after = reads
    // A new facts object with the same request items: nothing to draw again.
    act(() => publishNow(store))
    expect(reads).toBe(after)
    // An item that carries no request changes nothing for the reader.
    store.apply([{ op: 'started', id: 't2', kind: 'tool' }])
    act(() => publishNow(store))
    expect(reads).toBe(after)
    // The request's own item changes: the reader draws again.
    store.apply([{ op: 'completed', id: 't1', title: 'ls' }])
    act(() => publishNow(store))
    expect(reads).toBeGreaterThan(after)
    store.apply([{ op: 'completed', id: 't1', request_id: null }])
    act(() => publishNow(store))
    expect(screen.getByText('requests:')).toBeInTheDocument()
  })
})
