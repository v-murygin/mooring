import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

const root = resolve(__dirname, '..')

describe('web app identity', () => {
  it('the manifest names Mooring Panel with the short name Mooring', () => {
    const manifest = JSON.parse(readFileSync(resolve(root, 'public/manifest.webmanifest'), 'utf8'))
    expect(manifest.name).toBe('Mooring Panel')
    expect(manifest.short_name).toBe('Mooring')
  })

  it('index.html has the title Mooring Panel and the Home Screen title Mooring', () => {
    const html = readFileSync(resolve(root, 'index.html'), 'utf8')
    expect(html).toMatch(/<title>Mooring Panel<\/title>/)
    expect(html).toMatch(/name="apple-mobile-web-app-title" content="Mooring"/)
  })
})
