import { afterEach, describe, expect, it, vi } from 'vitest'

import { copyText } from './clipboard'

function withClipboard(value: unknown) {
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value })
}
afterEach(() => withClipboard(undefined))

describe('copyText', () => {
  it('writes the text and says true', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    withClipboard({ writeText })
    expect(await copyText('ls -la')).toBe(true)
    expect(writeText).toHaveBeenCalledWith('ls -la')
  })

  it('says false when the browser refuses', async () => {
    withClipboard({ writeText: vi.fn().mockRejectedValue(new Error('denied')) })
    expect(await copyText('x')).toBe(false)
  })

  it('says false when there is no clipboard', async () => {
    withClipboard(undefined)
    expect(await copyText('x')).toBe(false)
  })
})
