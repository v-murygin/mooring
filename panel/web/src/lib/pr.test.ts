import { describe, expect, it } from 'vitest'

import { PR_LABEL, prTone } from './pr'

describe('prTone', () => {
  it('paints what the owner must act on, and nothing else', () => {
    expect(prTone('checks_failing')).toBe('bad')
    expect(prTone('conflict')).toBe('bad')
    expect(prTone('changes_requested')).toBe('warn')
    expect(prTone('approved')).toBe('good')
    expect(prTone('merged')).toBe('good')
    for (const quiet of ['checks_pending', 'open', 'draft', 'closed'] as const) {
      expect(prTone(quiet)).toBe('idle')
    }
  })

  it('labels every status as core does', () => {
    expect(PR_LABEL).toEqual({
      merged: 'Merged', closed: 'Closed', conflict: 'Conflict', checks_failing: 'CI failing',
      changes_requested: 'Changes requested', checks_pending: 'CI running', approved: 'Approved',
      open: 'Open', draft: 'Draft',
    })
  })
})
