import { describe, expect, it } from 'vitest'

import { isMacDesktop, pairLink } from './pairLink'

const MAC = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Safari/605.1.15'
const IPHONE = 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15'

describe('pairLink', () => {
  it('pairLink builds wm-murygin://pair with the server and the code', () => {
    expect(pairLink('https://agents.murygin.app', 'ABCD2345'))
      .toBe('wm-murygin://pair?server=https%3A%2F%2Fagents.murygin.app&code=ABCD2345')
  })

  it('a code and a server are URL-encoded', () => {
    const link = pairLink('http://localhost:5173/a b', 'A&B=1')
    expect(link).toContain('server=http%3A%2F%2Flocalhost%3A5173%2Fa%20b')
    expect(link).toContain('code=A%26B%3D1')
  })

  it('isMacDesktop is true for a Mac with no touch points', () => {
    expect(isMacDesktop({ userAgent: MAC, maxTouchPoints: 0 })).toBe(true)
  })

  it('isMacDesktop is false for an iPad that reports Macintosh', () => {
    expect(isMacDesktop({ userAgent: MAC, maxTouchPoints: 5 })).toBe(false)
  })

  it('isMacDesktop is false for an iPhone', () => {
    expect(isMacDesktop({ userAgent: IPHONE, maxTouchPoints: 5 })).toBe(false)
  })
})
