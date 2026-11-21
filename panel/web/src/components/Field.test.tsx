import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'

import { Field } from './Field'

afterEach(cleanup)

describe('Field', () => {
  it('labels a control it wraps', () => {
    // Tests reach these controls by their label text, so the association is a
    // contract and not a nicety.
    render(<Field label="folder"><input /></Field>)
    expect(screen.getByLabelText('folder')).toBeInTheDocument()
  })

  it('labels a control it points at', () => {
    render(<Field label="session id" htmlFor="sid"><input id="sid" /></Field>)
    expect(screen.getByLabelText('session id')).toBeInTheDocument()
  })

  it('puts the rule in a popover the label opens, not in a title', () => {
    render(
      <Field label="folder" help="A path under one of the machine's roots.">
        <input />
      </Field>,
    )
    expect(screen.getByRole('button', { name: 'about folder' })).toBeInTheDocument()
  })

  it('keeps the help trigger out of the label', () => {
    // A button inside a label is also a click on the labelled control, so
    // opening the help would have focused the field it was explaining.
    render(<Field label="folder" help="rules"><input /></Field>)
    const trigger = screen.getByRole('button', { name: 'about folder' })
    expect(trigger.closest('label')).toBeNull()
  })

  it('marks itself invalid for the hint and the control to follow', () => {
    const { container } = render(
      <Field label="title" hint="Too long." invalid><input aria-invalid="true" /></Field>,
    )
    expect(container.firstElementChild).toHaveAttribute('data-invalid', 'true')
    expect(screen.getByText('Too long.').className).toContain('group-data-[invalid]:text-destructive')
  })

  it('renders the hint under the control', () => {
    render(<Field label="title" hint="Shown in the list and in Telegram."><input /></Field>)
    expect(screen.getByText('Shown in the list and in Telegram.')).toBeInTheDocument()
  })
})
