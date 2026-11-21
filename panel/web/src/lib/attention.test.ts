import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

// The module keeps what it captured across calls, so every test loads a fresh
// copy against a fresh head.
async function load() {
  vi.resetModules()
  return import('./attention')
}

const iconHrefs = () =>
  Array.from(document.querySelectorAll('link[rel~="icon"]')).map((l) => l.getAttribute('href'))

beforeEach(() => {
  // The head first: replacing it drops a <title> set before it.
  document.head.innerHTML =
    '<link rel="icon" href="/assets/icons/icon.svg" type="image/svg+xml" />' +
    '<link rel="icon" href="/assets/icons/icon-32.png" sizes="32x32" type="image/png" />'
  document.title = 'workflow-murygin'
})

afterEach(() => {
  document.head.innerHTML = ''
})

describe('attention', () => {
  it('counts in the title and dots the favicon while something waits', async () => {
    const { setAttention, ATTENTION_ICON } = await load()
    setAttention(2)
    expect(document.title).toBe('(2) workflow-murygin')
    expect(iconHrefs()).toEqual([ATTENTION_ICON, ATTENTION_ICON])
    setAttention(1)
    // The base is the original title, never the counted one.
    expect(document.title).toBe('(1) workflow-murygin')
  })

  it('restores the original title and icons at zero', async () => {
    const { setAttention } = await load()
    setAttention(3)
    setAttention(0)
    expect(document.title).toBe('workflow-murygin')
    expect(iconHrefs()).toEqual(['/assets/icons/icon.svg', '/assets/icons/icon-32.png'])
    expect(document.querySelectorAll('link[rel~="icon"]')[1]).toHaveAttribute('type', 'image/png')
  })

  it('restores on clearAttention, as the list does when it unmounts', async () => {
    const { setAttention, clearAttention } = await load()
    setAttention(1)
    clearAttention()
    expect(document.title).toBe('workflow-murygin')
    expect(iconHrefs()).toEqual(['/assets/icons/icon.svg', '/assets/icons/icon-32.png'])
  })

  it('writes nothing when the count has not changed', async () => {
    const { setAttention, clearAttention } = await load()
    // Zero before anything was shown is not a change.
    setAttention(0)
    clearAttention()
    expect(document.title).toBe('workflow-murygin')
    setAttention(2)
    document.title = 'changed by hand'
    const link = document.querySelector('link[rel~="icon"]') as HTMLLinkElement
    const spy = vi.spyOn(link, 'setAttribute')
    setAttention(2)
    expect(document.title).toBe('changed by hand')
    expect(spy).not.toHaveBeenCalled()
  })
})
