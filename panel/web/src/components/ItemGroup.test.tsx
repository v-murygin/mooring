import { afterEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { Monitor } from 'lucide-react'

import { Item, ItemGroup } from './ItemGroup'

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

const inRouter = (ui: React.ReactNode) => render(<MemoryRouter>{ui}</MemoryRouter>)

describe('ItemGroup', () => {
  it('is a section named by its title, with a list of rows and a footer', () => {
    inRouter(
      <ItemGroup title="System" footer="cswap 1.4.2">
        <Item title="Machines" to="/machines" />
        <Item title="Health" to="/health" />
      </ItemGroup>,
    )
    expect(screen.getByRole('region', { name: 'System' })).toBeInTheDocument()
    expect(screen.getByRole('heading', { level: 2, name: 'System' })).toBeInTheDocument()
    expect(screen.getAllByRole('listitem')).toHaveLength(2)
    expect(screen.getByText('cswap 1.4.2')).toBeInTheDocument()
  })

  it('renders a node title as given, for a heading at another level', () => {
    render(<ItemGroup title={<h3>Accounts</h3>}><Item title="#1" /></ItemGroup>)
    expect(screen.getByRole('heading', { level: 3, name: 'Accounts' })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { level: 2 })).toBeNull()
  })

  it('draws a divider between rows and none above the first or after the last', () => {
    const { container } = render(
      <ItemGroup>
        <Item title="one" />
        <>
          <Item title="two" />
          <Item title="three" />
        </>
      </ItemGroup>,
    )
    const rows = Array.from(container.querySelectorAll('li'))
    expect(rows).toHaveLength(3)
    // Each row's hairline sits on its TOP edge and is hidden on the first row
    // by `group-first/item:hidden` - which matches only a row that is its
    // list's first child, so the fragment changes nothing.
    for (const row of rows) {
      const divider = row.querySelector('[data-divider]') as HTMLElement
      expect(divider.className).toContain('top-0')
      expect(divider.className).toContain('group-first/item:hidden')
      expect(divider).toHaveAttribute('aria-hidden', 'true')
    }
    expect(rows.map((row) => row.matches(':first-child'))).toEqual([true, false, false])
    // Nothing follows the last row: no bottom rule.
    expect(rows[2].lastElementChild?.hasAttribute('data-divider')).toBe(false)
  })

  it('insets the divider to the text column past an icon tile', () => {
    const { container } = render(
      <ItemGroup>
        <Item title="plain" />
        <Item title="with icon" icon={<Monitor />} />
      </ItemGroup>,
    )
    const [plain, withIcon] = Array.from(container.querySelectorAll('[data-divider]'))
    expect(plain.className).toContain('left-4')
    expect(withIcon.className).toContain('left-14')
  })
})

describe('Item', () => {
  it('is a link named by its title alone', () => {
    inRouter(<ItemGroup><Item title="Machines" subtitle="2 online" detail="3" to="/machines" chevron /></ItemGroup>)
    const link = screen.getByRole('link', { name: 'Machines' })
    expect(link).toHaveAttribute('href', '/machines')
    expect(link).toHaveAccessibleDescription('2 online')
    expect(screen.getByText('Machines').className).toContain('font-medium')
    expect(link.querySelector('svg')).toHaveAttribute('aria-hidden', 'true')
  })

  it('is a button with onClick, named by aria-label when given, with aria-pressed', () => {
    const onClick = vi.fn()
    render(
      <ItemGroup>
        <Item title="Dark" onClick={onClick} selected aria-pressed />
        <Item title={<span>Light</span>} aria-label="Light theme" onClick={() => {}} aria-pressed={false} />
      </ItemGroup>,
    )
    const dark = screen.getByRole('button', { name: 'Dark' })
    expect(dark).toHaveAttribute('aria-pressed', 'true')
    // Selected draws a check, hidden from the reader (aria-pressed says it).
    expect(dark.querySelector('svg')).toHaveAttribute('aria-hidden', 'true')
    fireEvent.click(dark)
    expect(onClick).toHaveBeenCalledTimes(1)
    expect(screen.getByRole('button', { name: 'Light theme' })).toHaveAttribute('aria-pressed', 'false')
  })

  it('is a plain row with neither, and not a control', () => {
    render(<ItemGroup><Item title="Agent version" detail="0.4.2" /></ItemGroup>)
    expect(screen.queryByRole('button')).toBeNull()
    expect(screen.queryByRole('link')).toBeNull()
    expect(screen.getByText('0.4.2')).toBeInTheDocument()
  })

  it('draws a destructive row with its title in the bad tone', () => {
    render(<ItemGroup><Item title="Remove machine" destructive onClick={() => {}} /></ItemGroup>)
    expect(screen.getByText('Remove machine').className).toContain('text-st-bad')
  })

  it('greys a disabled row and turns a disabled link into a plain row', () => {
    inRouter(
      <ItemGroup>
        <Item title="Stop session" onClick={() => {}} disabled />
        <Item title="Open machine" to="/machines" disabled />
      </ItemGroup>,
    )
    expect(screen.getByRole('button', { name: 'Stop session' })).toBeDisabled()
    expect(screen.queryByRole('link')).toBeNull()
    expect(screen.getByText('Open machine').closest('div')?.className).toContain('opacity-50')
  })

  it('copies its value with a named button beside the row, never inside it', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    render(<ItemGroup><Item title="Folder" detail="~/p/wm" copy="/Users/me/p/wm" onClick={() => {}} /></ItemGroup>)
    const copy = screen.getByRole('button', { name: 'Copy Folder' })
    expect(screen.getByRole('button', { name: 'Folder' }).contains(copy)).toBe(false)
    await act(async () => { fireEvent.click(copy) })
    expect(writeText).toHaveBeenCalledWith('/Users/me/p/wm')
    expect(screen.getByRole('status').textContent).toBe('Copied')
  })

  it('says so, visibly, when the browser refuses the copy', async () => {
    const writeText = vi.fn().mockRejectedValue(new Error('denied'))
    Object.defineProperty(navigator, 'clipboard', { value: { writeText }, configurable: true })
    render(<ItemGroup><Item title="Session id" copy="cs-412" /></ItemGroup>)
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Copy Session id' })) })
    const status = screen.getByRole('status')
    expect(status.textContent).toBe('Not copied')
    expect(status.className).not.toContain('sr-only')
  })
})
