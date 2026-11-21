import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'

import { Confirm } from './Confirm'

afterEach(cleanup)

describe('Confirm', () => {
  it('confirms on a click when nothing has to be typed', () => {
    // The plain dialog's shape, unchanged by the typed variant below.
    const onConfirm = vi.fn()
    render(<Confirm title="Switch to account 2?" detail="for new sessions on mac-studio"
                    onConfirm={onConfirm} onCancel={() => {}} />)
    fireEvent.click(screen.getByRole('button', { name: 'Accept' }))
    expect(onConfirm).toHaveBeenCalledOnce()
  })

  it('will not confirm until the exact word is typed', () => {
    // What this catches is a MISCLICK, and that is all it catches - anyone
    // past Cloudflare Access can type "7" as easily as they can click.
    const onConfirm = vi.fn()
    render(<Confirm title="Remove machine #7?" detail="its token stops working"
                    confirmLabel="Remove" typed="7"
                    onConfirm={onConfirm} onCancel={() => {}} />)
    const button = screen.getByRole('button', { name: 'Remove' })
    fireEvent.click(button)
    expect(onConfirm).not.toHaveBeenCalled()

    fireEvent.change(screen.getByRole('textbox'), { target: { value: '8' } })
    fireEvent.click(button)
    expect(onConfirm).not.toHaveBeenCalled()

    fireEvent.change(screen.getByRole('textbox'), { target: { value: '7' } })
    fireEvent.click(button)
    expect(onConfirm).toHaveBeenCalledOnce()
  })

  it('cancels without typing anything', () => {
    const onCancel = vi.fn()
    render(<Confirm title="Remove machine #7?" detail="its token stops working"
                    typed="7" onConfirm={() => {}} onCancel={onCancel} />)
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(onCancel).toHaveBeenCalledOnce()
  })

  it('confirms on Enter once the word is typed, and not before', () => {
    // The field is autoFocused so the owner can type the id immediately, which
    // makes Enter the key a keyboard reaches for at the end of it - and it did
    // nothing at all until the field grew a form around it.
    const onConfirm = vi.fn()
    const { container } = render(
      <Confirm title="Remove machine #7?" detail="its token stops working"
               confirmLabel="Remove" typed="7"
               onConfirm={onConfirm} onCancel={() => {}} />,
    )
    const form = container.ownerDocument.querySelector('form')
    if (!form) throw new Error('the typed confirmation has no form')

    fireEvent.submit(form)
    expect(onConfirm).not.toHaveBeenCalled()

    fireEvent.change(screen.getByRole('textbox'), { target: { value: '7' } })
    fireEvent.submit(form)
    expect(onConfirm).toHaveBeenCalledOnce()
  })

  it('is loud only when the call site says the action cannot be undone', () => {
    // Stop cannot be undone and asks for nothing to be typed. Severity used
    // to be read off `typed`, which made the one irreversible press in the panel
    // the quietest button in its own dialog.
    render(<Confirm title="Stop session #7?" detail="ends claude in cs-7" destructive
                    confirmLabel="Stop" onConfirm={() => {}} onCancel={() => {}} />)
    // `destructiveSolid`: the fill itself, not the outline's hover tint.
    expect(screen.getByRole('button', { name: 'Stop' }).className)
      .toMatch(/(^|\s)bg-destructive(\s|$)/)

    cleanup()
    render(<Confirm title="Switch to account 2?" detail="for new sessions on mac-studio"
                    confirmLabel="Switch" onConfirm={() => {}} onCancel={() => {}} />)
    expect(screen.getByRole('button', { name: 'Switch' }).className)
      .not.toContain('destructive')
  })

  it('asks for a session id with the keyboard the id was copied from', () => {
    // The id is digits the owner just read off the screen, and an alphabetic,
    // autocapitalising keyboard for them would make one action disagree with itself.
    render(<Confirm title="Stop session #7?" detail="ends claude in cs-7"
                    confirmLabel="Stop" typed="7"
                    onConfirm={() => {}} onCancel={() => {}} />)
    const field = screen.getByRole('textbox')
    expect(field).toHaveAttribute('inputmode', 'numeric')
    expect(field).toHaveAttribute('pattern', '[0-9]*')
    expect(field).toHaveAttribute('autocapitalize', 'off')
    expect(field).toHaveAttribute('spellcheck', 'false')
    expect(field.className).toContain('machine')
  })

  it('leaves the keyboard alone when the challenge is not a number', () => {
    // `typed` is a string, and a numeric `pattern` would refuse the only answer
    // the button accepts.
    render(<Confirm title="Do the thing?" detail="the thing" typed="delete"
                    onConfirm={() => {}} onCancel={() => {}} />)
    const field = screen.getByRole('textbox')
    expect(field).toHaveAttribute('inputmode', 'text')
    expect(field).not.toHaveAttribute('pattern')
  })

})
