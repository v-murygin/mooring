import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'

import { Age } from './Age'

afterEach(cleanup)

const minutesAgo = (n: number) => new Date(Date.now() - n * 60000).toISOString()

describe('Age', () => {
  it('puts the exact instant in the DOM without hiding it in a title', () => {
    // A title is unreachable on touch, and the stated reader is on a phone.
    const iso = minutesAgo(90)
    render(<Age iso={iso} />)
    const time = screen.getByText('1h 30m')
    expect(time.tagName).toBe('TIME')
    expect(time).toHaveAttribute('datetime', iso)
    expect(time).not.toHaveAttribute('title')
  })

  it('warns past the threshold and stays quiet before it', () => {
    // Past the threshold a "running" session is not progress.
    const { unmount } = render(<Age iso={minutesAgo(30)} warnAfterMin={20} />)
    expect(screen.getByText('30m').className).toContain('st-warn')
    unmount()
    render(<Age iso={minutesAgo(5)} warnAfterMin={20} />)
    expect(screen.getByText('5m').className).toContain('text-muted-foreground')
  })

  it('draws a missing timestamp as the placeholder it is', () => {
    render(<Age iso={null} />)
    expect(screen.getByText('-').className).toContain('text-muted-foreground')
  })

  it('counts seconds under a minute for a heartbeat, and minutes above', () => {
    // A machine beats every few seconds: minutes alone would say "0m" for
    // every healthy beat.
    const { unmount } = render(<Age iso={new Date(Date.now() - 6000).toISOString()} seconds />)
    expect(screen.getByText('6s').tagName).toBe('TIME')
    unmount()
    render(<Age iso={minutesAgo(3)} seconds />)
    expect(screen.getByText('3m')).toBeInTheDocument()
  })

  it('lines up in a column', () => {
    render(<Age iso={minutesAgo(3)} />)
    // Tabular sans, not mono: a duration is a number (spec 2.2).
    expect(screen.getByText('3m').className).toContain('num')
  })
})
