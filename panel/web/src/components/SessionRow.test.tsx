import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

import type { SessionRow as Row } from '@/api/sessions'
import { SessionRow } from './SessionRow'

function row(over: Partial<Row> = {}): Row {
  return {
    id: 42, machine_id: 2, machine_name: 'studio', online: true, account: 1, origin: 'platform',
    title: 'Fix it', cwd: '/Users/me/Development/app', model: 'opus', effort: 'high',
    permission_mode: 'auto', state: 'running', display_state: 'running', needs_input_kind: null,
    markers: [], generation: 0, meta: {}, created_at: '2026-11-20T10:00:00Z',
    last_activity_at: '2026-11-20T10:05:00Z', ended_at: null, end_reason: null,
    tmux_name: 'cs-42', ...over,
  }
}

function show(r: Row, current = false) {
  render(<MemoryRouter><ul><SessionRow row={r} current={current} /></ul></MemoryRouter>)
  return screen.getByRole('listitem')
}

afterEach(cleanup)

describe('SessionRow', () => {
  it('one link covers the row and is named by the title', () => {
    const item = show(row())
    const links = screen.getAllByRole('link')
    expect(links).toHaveLength(1)
    expect(links[0]).toHaveAccessibleName('Fix it')
    expect(links[0]).toHaveAttribute('href', '/sessions/42')
    // The stretched box over the whole row, which is the positioned parent.
    expect(links[0].className).toContain('after:absolute')
    expect(links[0].className).toContain('after:inset-0')
    expect(item.className).toContain('relative')
    expect(links[0]).not.toHaveAttribute('aria-current')
  })

  it('a needs input row shows the first line of its question', () => {
    const item = show(row({
      state: 'needs_input', display_state: 'needs_input',
      markers: [{ id: 3, kind: 'question', text: 'Which layout should the iPad use?\n1. Split' }],
    }))
    const line = screen.getByText('Which layout should the iPad use?')
    expect(line.className).toContain('text-st-blocked')
    expect(screen.queryByText(/1\. Split/)).toBeNull()
    expect(item.className).toContain('border-l-st-blocked')
  })

  it('a running row has no question line and no signal rail', () => {
    const item = show(row({ markers: [{ id: 3, kind: 'question', text: 'stale text' }] }))
    expect(screen.queryByText('stale text')).toBeNull()
    expect(item.className).not.toContain('border-l-st-blocked')
  })

  it('the origin is a word for the reader beside its icon', () => {
    show(row({ origin: 'external' }))
    const word = screen.getByText('external')
    expect(word).toHaveClass('sr-only')
  })

  it('an ended row mutes its title', () => {
    show(row({ state: 'ended', display_state: 'ended' }))
    expect(screen.getByRole('link', { name: 'Fix it' })).toHaveClass('text-muted-foreground')
  })

  it('the current row is marked for the reader', () => {
    show(row(), true)
    expect(screen.getByRole('link', { name: 'Fix it' })).toHaveAttribute('aria-current', 'page')
  })
})
