import { afterEach, describe, expect, it, vi } from 'vitest'

import { listFolders, watchdogCommand } from '@/api/machines'

afterEach(() => vi.unstubAllGlobals())

function stub() {
  const fetchMock = vi.fn().mockImplementation(async () => new Response('{}', { status: 200 }))
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

describe('machines api', () => {
  it('listFolders encodes the path', async () => {
    const fetchMock = stub()
    await listFolders(4, '/a b/&c')
    expect(fetchMock.mock.calls[0][0]).toBe('/_api/machines/4/folders?path=%2Fa%20b%2F%26c')
  })

  it('watchdogCommand sends the tag only for update', async () => {
    const fetchMock = stub()
    await watchdogCommand(4, 'update', 'v0.2.0')
    await watchdogCommand(4, 'restart', 'v0.2.0')
    expect(fetchMock.mock.calls[0][0]).toBe('/_api/machines/4/watchdog/update')
    expect(JSON.parse(fetchMock.mock.calls[0][1].body)).toEqual({ tag: 'v0.2.0' })
    expect(fetchMock.mock.calls[1][0]).toBe('/_api/machines/4/watchdog/restart')
    expect(JSON.parse(fetchMock.mock.calls[1][1].body)).toEqual({})
  })
})
