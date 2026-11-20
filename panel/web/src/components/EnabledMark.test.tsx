import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'

import { EnabledMark } from './EnabledMark'

afterEach(cleanup)

describe('EnabledMark', () => {
  it('says in words what the glyph says in colour', () => {
    // The emoji was the only carrier at three sites, on the boolean that decides
    // whether the Mac starts posting.
    render(<EnabledMark enabled name="reddit-round" />)
    expect(screen.getByText('🟢')).toHaveAttribute('aria-hidden', 'true')
    expect(screen.getByText('on')).toBeInTheDocument()
    expect(screen.getByText('reddit-round').className).toContain('machine')
  })

  it('reads off when it is off, in the word the button used to get there', () => {
    // Turn off is the only control over this boolean, so the row may not answer
    // with a different word for the state that button just set.
    render(<EnabledMark enabled={false} name="nightly" />)
    expect(screen.getByText('off')).toBeInTheDocument()
  })
})
