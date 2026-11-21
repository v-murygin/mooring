import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

import { CopyLine } from './CopyLine'

afterEach(cleanup)

// jsdom ships no clipboard at all, so without this every copy takes the refusal
// path and the success path would never be tested. Installed with
// defineProperty because `navigator.clipboard` is declared readonly.
function withClipboard(writeText: (t: string) => Promise<void>) {
  Object.defineProperty(navigator, 'clipboard', {
    configurable: true,
    value: { writeText },
  })
}

beforeEach(() => { withClipboard(() => Promise.resolve()) })

describe('CopyLine', () => {
  it('names what it copies, because a machine screen renders a dozen of these', () => {
    render(<CopyLine value="~/src/app" label="folder" />)
    expect(screen.getByRole('button', { name: 'copy folder' })).toBeInTheDocument()
  })

  it('says so when the write lands', async () => {
    const writeText = vi.fn(() => Promise.resolve())
    withClipboard(writeText)
    render(<CopyLine value="  ~/src/app  " />)
    fireEvent.click(screen.getByRole('button', { name: 'copy' }))
    // Trimmed: the reason to copy this is to paste it into a shell.
    expect(writeText).toHaveBeenCalledWith('~/src/app')
    await waitFor(() => screen.getByRole('button', { name: 'copied' }))
  })

  it('says so when the browser refuses, instead of looking like a success', async () => {
    withClipboard(() => Promise.reject(new Error('denied')))
    render(<CopyLine value="~/src/app" />)
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'copy' }))
    })
    // The line names the escape hatch as well as the failure: the value is on
    // screen and selectable, so a refusal is not a dead end.
    expect(screen.getByRole('alert')).toHaveTextContent(
      'Could not copy - the browser refused. Select the text and copy it by hand.',
    )
  })

  it('withholds the button from a value that would submit a shell line', () => {
    render(<CopyLine value={'~/src/app\nrm -rf .'} />)
    expect(screen.queryByRole('button')).toBeNull()
    expect(
      screen.getByText('Not copyable - it contains a line break. Select the part you need.')
        .className,
    ).toContain('st-warn')
  })

  it('draws a missing value as the placeholder it is', () => {
    render(<CopyLine value={null} />)
    expect(screen.getByText('-').className).toContain('text-muted-foreground')
  })

  it('block draws the value in a full-width mono well', () => {
    render(<CopyLine value="wm install --watchdog" label="watchdog command" block />)
    const value = screen.getByText('wm install --watchdog')
    expect(value.className).toContain('bg-well')
    expect(value.parentElement?.className).toContain('w-full')
    expect(screen.getByRole('button', { name: 'copy watchdog command' })).toHaveTextContent('Copy')
  })
})
