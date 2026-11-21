import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

import type { SessionDetail } from '@/api/sessions'
import { SessionHeader } from './SessionHeader'

function detail(over: Partial<SessionDetail['session']> = {}): SessionDetail {
  return {
    session: {
      id: 42, machine_id: 2, machine_name: 'studio', online: true, account: 1, origin: 'platform',
      title: 'Fix it', cwd: '/Users/me/app', model: 'opus', effort: 'high', permission_mode: 'auto',
      state: 'running', display_state: 'running', needs_input_kind: null, markers: [],
      generation: 3, meta: {}, created_at: '2026-11-20T10:00:00Z', last_activity_at: null,
      ended_at: null, end_reason: null, tmux_name: 'cs-42', report: null, report_status: null,
      report_attachments: null, ...over,
    },
    events: [],
    answer: { buttons: [], reason: null },
  }
}

function reply(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status })
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('SessionHeader', () => {
  it('an expired stop says the machine is unreachable', async () => {
    vi.stubGlobal('fetch', vi.fn().mockImplementation(async (url: string) =>
      url.includes('/commands/')
        ? reply({ command: { id: 'c1', type: 'stop', status: 'expired', detail: null } })
        : reply({ command_id: 'c1' }, 201)))
    render(
      <MemoryRouter>
        <SessionHeader detail={detail()} machine={null} onChanged={() => {}} />
      </MemoryRouter>,
    )
    fireEvent.click(screen.getByRole('button', { name: 'Stop session' }))
    fireEvent.click(screen.getByRole('button', { name: 'Stop' }))
    expect(await screen.findByText('studio is unreachable - not done')).toBeInTheDocument()
    expect(screen.queryByText('Stopping...')).toBeNull()
  })

  it('shows the fields with permission mode and generation', () => {
    render(
      <MemoryRouter>
        <SessionHeader
          detail={detail({ meta: { label: 'Panel work' } })}
          machine={null}
          onChanged={() => {}}
        />
      </MemoryRouter>,
    )
    expect(screen.getByRole('heading', { level: 1, name: 'Fix it' })).toBeInTheDocument()
    expect(screen.getByText('Panel work')).toBeInTheDocument()
    expect(screen.getByText('auto')).toBeInTheDocument()
    expect(screen.getByText('3')).toBeInTheDocument()
    expect(screen.getByText('opus / high')).toBeInTheDocument()
  })

  it('offers Resume in platform for an ended external session and no Stop', () => {
    render(
      <MemoryRouter>
        <SessionHeader
          detail={detail({ origin: 'external', state: 'ended', display_state: 'ended' })}
          machine={null}
          onChanged={() => {}}
        />
      </MemoryRouter>,
    )
    expect(screen.getByRole('button', { name: 'Resume in platform' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Stop session' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Resume' })).toBeNull()
  })
})
