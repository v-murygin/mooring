import { afterEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

const telegram = vi.hoisted(() => ({
  getBot: vi.fn(async () => ({
    configured: true, source: 'panel', bot_id: 1, username: 'mybot', token_readable: true, status: null,
  })),
  listChats: vi.fn(async () => [
    { chat_id: 42, title: 'Ops chat', muted: false, linked_at: '2026-11-22T09:00:00Z', refusing: false },
  ]),
}))
vi.mock('@/api/telegram', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/telegram')>()), ...telegram,
}))

import { Settings } from './Settings'

afterEach(cleanup)

describe('Settings', () => {
  it('Settings links to Machines, Schedules and Health and holds the theme', () => {
    render(<MemoryRouter><Settings /></MemoryRouter>)
    expect(screen.getByRole('heading', { level: 1, name: 'Settings' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Machines' })).toHaveAttribute('href', '/machines')
    expect(screen.getByRole('link', { name: 'Schedules' })).toHaveAttribute('href', '/schedules')
    expect(screen.getByRole('link', { name: 'Health' })).toHaveAttribute('href', '/health')
    // System lists them in the nav's order.
    const system = screen.getByRole('region', { name: 'System' })
    expect(within(system).getAllByRole('link').map((a) => a.textContent)).toEqual(['Machines', 'Schedules', 'Health'])
    expect(screen.getByRole('button', { name: 'Light' })).toHaveAttribute('aria-pressed')
    expect(screen.getByRole('button', { name: 'Dark' })).toHaveAttribute('aria-pressed')
    expect(screen.getByRole('button', { name: 'System' })).toHaveAttribute('aria-pressed')
  })

  it('the header names Mooring Panel', () => {
    render(<MemoryRouter><Settings /></MemoryRouter>)
    expect(screen.getByText('Mooring Panel', { selector: 'p' })).toBeInTheDocument()
  })

  it('the Telegram section shows the bot and its linked chats', async () => {
    render(<MemoryRouter><Settings /></MemoryRouter>)
    await act(async () => {})
    const section = screen.getByRole('region', { name: 'Telegram' })
    expect(within(section).getByText(/Connected as/)).toHaveTextContent('Connected as @mybot')
    expect(within(section).getByText('Ops chat')).toBeInTheDocument()
    expect(within(section).getByRole('button', { name: 'Link a chat' })).toBeInTheDocument()
  })
})
