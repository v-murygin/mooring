import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'

import { Field } from './Field'

afterEach(cleanup)

describe('Field', () => {
  it('labels a control it wraps', () => {
    // Five test files reach these controls by their label text, so the
    // association is a contract and not a nicety.
    render(<Field label="cron"><input /></Field>)
    expect(screen.getByLabelText('cron')).toBeInTheDocument()
  })

  it('labels a control it points at', () => {
    render(<Field label="task id" htmlFor="tid"><input id="tid" /></Field>)
    expect(screen.getByLabelText('task id')).toBeInTheDocument()
  })

  it('puts the rule in a popover the label opens, not in a title', () => {
    render(
      <Field label="cron" help="Five fields. Ranges are refused.">
        <input />
      </Field>,
    )
    expect(screen.getByRole('button', { name: 'about cron' })).toBeInTheDocument()
  })

  it('keeps the help trigger out of the label', () => {
    // A button inside a label is also a click on the labelled control, so
    // opening the help would have focused the field it was explaining.
    render(<Field label="cron" help="rules"><input /></Field>)
    const trigger = screen.getByRole('button', { name: 'about cron' })
    expect(trigger.closest('label')).toBeNull()
  })

  it('renders the hint under the control', () => {
    render(<Field label="priority" hint="Lower runs first. Unset is 2."><input /></Field>)
    expect(screen.getByText('Lower runs first. Unset is 2.')).toBeInTheDocument()
  })
})
