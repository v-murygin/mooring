import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

import type { SessionDetail } from '@/api/sessions'
import { ShellContext } from '@/components/useShell'
import { SessionHeader } from './SessionHeader'

function detail(over: Partial<SessionDetail['session']> = {}): SessionDetail {
  return {
    session: {
      id: 42, machine_id: 2, machine_name: 'studio', online: true, account: 1, origin: 'platform',
      title: 'Fix it', cwd: '/Users/me/app', model: 'opus', effort: 'high', permission_mode: 'auto',
      state: 'running', display_state: 'running', needs_input_kind: null, markers: [], agent: 'claude',
      generation: 3, meta: {}, created_at: '2026-11-20T10:00:00Z', last_activity_at: null,
      ended_at: null, end_reason: null, tmux_name: 'cs-42', report: null, report_status: null,
      report_attachments: null, ...over,
    },
    events: [],
    answer: { buttons: [], reason: null },
  }
}

afterEach(() => {
  cleanup()
})

describe('SessionHeader', () => {
  it('shows the title, the state, the machine and the cs-id, and a way back to Sessions', () => {
    render(
      <MemoryRouter>
        <SessionHeader detail={detail()} infoOpen={false} onOpenInfo={() => {}} onToggleInfo={() => {}} />
      </MemoryRouter>,
    )
    expect(screen.getByRole('heading', { level: 1, name: 'Fix it' })).toBeInTheDocument()
    expect(screen.getByText('running')).toBeInTheDocument()
    expect(screen.getByText('studio')).toBeInTheDocument()
    expect(screen.getByText('cs-42')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Sessions' })).toHaveAttribute('href', '/')
  })

  it("names the session by the owner's title, else the agent's, else cs-N, and shows the agent", () => {
    const shown = (over: Partial<SessionDetail['session']>) => {
      render(
        <MemoryRouter>
          <SessionHeader detail={detail(over)} infoOpen={false} onOpenInfo={() => {}} onToggleInfo={() => {}} />
        </MemoryRouter>,
      )
      const name = screen.getByRole('heading', { level: 1 }).textContent
      const id = screen.queryByText('cs-42') !== null
      const agent = screen.queryByText('Claude') !== null
      cleanup()
      return { name, id, agent }
    }
    expect(shown({ title: 'Mine', agent_title: 'Agent name' })).toEqual({ name: 'Mine', id: true, agent: true })
    expect(shown({ title: null, agent_title: 'Agent name' })).toEqual({ name: 'Agent name', id: true, agent: true })
    // with no name at all the heading is cs-42, and the subtitle does not say it twice
    expect(shown({ title: null, agent_title: null })).toEqual({ name: 'cs-42', id: true, agent: true })
    render(
      <MemoryRouter>
        <SessionHeader detail={detail({ title: null })} infoOpen={false} onOpenInfo={() => {}} onToggleInfo={() => {}} />
      </MemoryRouter>,
    )
    expect(screen.getAllByText('cs-42')).toHaveLength(1)
  })

  it('the title opens Session info and the info button toggles it, saying whether it is open', () => {
    const onOpenInfo = vi.fn()
    const onToggleInfo = vi.fn()
    const { rerender } = render(
      <MemoryRouter>
        <SessionHeader detail={detail()} infoOpen={false} onOpenInfo={onOpenInfo} onToggleInfo={onToggleInfo} />
      </MemoryRouter>,
    )
    fireEvent.click(screen.getByRole('button', { name: 'Fix it' }))
    expect(onOpenInfo).toHaveBeenCalledTimes(1)
    const info = screen.getByRole('button', { name: 'Session info' })
    expect(info).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(info)
    expect(onToggleInfo).toHaveBeenCalledTimes(1)
    rerender(
      <MemoryRouter>
        <SessionHeader detail={detail()} infoOpen onOpenInfo={onOpenInfo} onToggleInfo={onToggleInfo} />
      </MemoryRouter>,
    )
    expect(screen.getByRole('button', { name: 'Session info' })).toHaveAttribute('aria-expanded', 'true')
  })

  it("keeps the corner clear for the shell's Show sidebar button while the sidebar is hidden", () => {
    const header = (sidebarOpen: boolean) => {
      cleanup()
      render(
        <ShellContext.Provider value={{ sidebarOpen, setSidebarOpen: () => {} }}>
          <MemoryRouter>
            <SessionHeader detail={detail()} infoOpen={false} onOpenInfo={() => {}} onToggleInfo={() => {}} />
          </MemoryRouter>
        </ShellContext.Provider>,
      )
      return screen.getByRole('banner')
    }
    expect(header(true)).not.toHaveClass('md:pl-16')
    expect(header(false)).toHaveClass('md:pl-16')
  })

  it('does not draw a one-tab pill, but keeps the tab for a reader and shows it on focus', () => {
    const tabs = <div role="tablist"><button type="button" role="tab" aria-selected="true">Chat</button></div>
    render(
      <MemoryRouter>
        <SessionHeader detail={detail()} infoOpen={false} onOpenInfo={() => {}} onToggleInfo={() => {}} tabs={tabs} oneTab />
      </MemoryRouter>,
    )
    const holder = screen.getByRole('tab', { name: 'Chat' }).closest('[role=tablist]')!.parentElement!
    expect(holder).toHaveClass('sr-only', 'focus-within:not-sr-only')
    cleanup()
    render(
      <MemoryRouter>
        <SessionHeader detail={detail()} infoOpen={false} onOpenInfo={() => {}} onToggleInfo={() => {}} tabs={tabs} />
      </MemoryRouter>,
    )
    expect(screen.getByRole('tab', { name: 'Chat' }).closest('[role=tablist]')!.parentElement).not.toHaveClass('sr-only')
  })

  it("draws an offline Mac's state as the WifiOff glyph beside the word", () => {
    const { container } = render(
      <MemoryRouter>
        <SessionHeader
          detail={detail({ online: false, display_state: 'unknown - machine offline' })}
          infoOpen={false}
          onOpenInfo={() => {}}
          onToggleInfo={() => {}}
        />
      </MemoryRouter>,
    )
    expect(screen.getByText('machine offline')).toBeInTheDocument()
    expect(container.querySelector('[data-state] svg.lucide-wifi-off')).not.toBeNull()
  })

  it('says Archived in the status line of an archived session, and nothing of it otherwise', () => {
    render(
      <MemoryRouter>
        <SessionHeader detail={detail({ state: 'ended', display_state: 'ended', archived_at: '2026-11-21T09:00:00Z' })}
          infoOpen={false} onOpenInfo={() => {}} onToggleInfo={() => {}} />
      </MemoryRouter>,
    )
    expect(screen.getByText('Archived')).toBeInTheDocument()
    cleanup()
    render(
      <MemoryRouter>
        <SessionHeader detail={detail({ state: 'ended', display_state: 'ended', archived_at: null })}
          infoOpen={false} onOpenInfo={() => {}} onToggleInfo={() => {}} />
      </MemoryRouter>,
    )
    expect(screen.queryByText('Archived')).toBeNull()
  })
})
