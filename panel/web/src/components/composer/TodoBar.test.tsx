import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'

import { LiveFactsContext, NO_FACTS, type LiveFacts, type Todo } from '@/chat/derive'
import { ComposerAbove } from './ComposerAbove'
import { TodoBar } from './TodoBar'

afterEach(cleanup)

const SEVEN: Todo[] = [
  { content: 'Read the spec', status: 'completed' },
  { content: 'Write the tests', status: 'completed' },
  { content: 'Build it', status: 'completed' },
  { content: 'Run tests', status: 'in_progress', activeForm: 'Running tests' },
  { content: 'Fix lint', status: 'pending' },
  { content: 'Screenshots', status: 'pending' },
  { content: 'Commit', status: 'pending' },
]

describe('TodoBar', () => {
  it('says "3 of 7" and the in-progress item in its active form', () => {
    render(<TodoBar todos={SEVEN} />)
    const row = screen.getByRole('button')
    expect(row).toHaveTextContent('3 of 7 done')
    expect(within(row).getByText('Running tests')).toBeInTheDocument()
    expect(row).toHaveAttribute('aria-expanded', 'false')
  })

  it("falls back to the item's text without an active form", () => {
    const todos = SEVEN.map((t) => (t.status === 'in_progress' ? { content: t.content, status: t.status } : t))
    render(<TodoBar todos={todos} />)
    expect(within(screen.getByRole('button')).getByText('Run tests')).toBeInTheDocument()
  })

  it('is hidden when every item is completed, or there is no list', () => {
    const done = SEVEN.map((t) => ({ ...t, status: 'completed' as const }))
    const { container, rerender } = render(<TodoBar todos={done} />)
    expect(container).toBeEmptyDOMElement()
    rerender(<TodoBar todos={null} />)
    expect(container).toBeEmptyDOMElement()
    rerender(<TodoBar todos={[]} />)
    expect(container).toBeEmptyDOMElement()
  })

  it('expands to the whole list with a word per state', () => {
    render(<TodoBar todos={SEVEN} />)
    expect(screen.queryByRole('list')).toBeNull()
    fireEvent.click(screen.getByRole('button'))
    expect(screen.getByRole('button')).toHaveAttribute('aria-expanded', 'true')
    const items = within(screen.getByRole('list')).getAllByRole('listitem')
    expect(items.map((li) => li.textContent)).toEqual([
      'done: Read the spec', 'done: Write the tests', 'done: Build it', 'doing: Run tests',
      'to do: Fix lint', 'to do: Screenshots', 'to do: Commit',
    ])
    fireEvent.click(screen.getByRole('button'))
    expect(screen.queryByRole('list')).toBeNull()
  })
})

describe('ComposerAbove', () => {
  const above = (facts: Partial<LiveFacts>, gauge: boolean) => render(
    <LiveFactsContext.Provider value={{ ...NO_FACTS, ...facts }}><ComposerAbove gauge={gauge} /></LiveFactsContext.Provider>,
  )

  it('carries the todo bar always and the gauge only when asked', () => {
    const facts = { todos: SEVEN, contextTokens: 124_000, model: 'claude-sonnet-5-5' }
    above(facts, false)
    expect(screen.getByRole('button')).toHaveTextContent('3 of 7 done')
    expect(screen.queryByText(/^Context about/)).toBeNull()
    cleanup()
    above(facts, true)
    expect(screen.getByText('Context about 12% used (124k of 1M tokens, estimate)')).toBeInTheDocument()
  })

  it('renders nothing when there is nothing to show, so the dock keeps no gap', () => {
    const done = SEVEN.map((t) => ({ ...t, status: 'completed' as const }))
    expect(above({ todos: done, contextTokens: 5 }, false).container).toBeEmptyDOMElement()
    cleanup()
    expect(above({}, true).container).toBeEmptyDOMElement()
  })
})
