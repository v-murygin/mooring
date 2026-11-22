import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { downscale, HEIC_REFUSED, NOT_THIS_KIND } from '@/lib/images'

/** jsdom decodes and draws nothing: the bitmap is a size, the canvas records
 *  what is asked of it, and its alpha channel is what the test says. */
let bitmap: { width: number; height: number } | Error
let alpha = 255
let pngSize = 1000
const drawn: Array<{ width: number; height: number }> = []
const encoded: Array<{ type: string; quality?: number }> = []

beforeEach(() => {
  drawn.length = 0
  encoded.length = 0
  alpha = 255
  pngSize = 1000
  vi.stubGlobal('createImageBitmap', vi.fn(async () => {
    if (bitmap instanceof Error) throw bitmap
    return { ...bitmap, close: vi.fn() }
  }))
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation(function (this: HTMLCanvasElement) {
    return {
      drawImage: () => drawn.push({ width: this.width, height: this.height }),
      getImageData: () => ({ data: new Uint8ClampedArray([0, 0, 0, alpha, 0, 0, 0, 255]) }),
      fillRect: () => {},
    } as unknown as CanvasRenderingContext2D
  } as never)
  vi.spyOn(HTMLCanvasElement.prototype, 'toBlob').mockImplementation((cb, type, quality) => {
    encoded.push({ type: type ?? 'image/png', quality })
    const size = type === 'image/png' ? pngSize : 500
    cb(new Blob([new Uint8Array(size)], { type: type ?? 'image/png' }))
  })
})
afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

const file = (name: string, type: string, size = 100) => new File([new Uint8Array(size)], name, { type })

describe('downscale', () => {
  it('a 3000 px image comes down to 2000 on its long edge, as JPEG 0.85', async () => {
    bitmap = { width: 3000, height: 1500 }
    const out = await downscale(file('shot.jpg', 'image/jpeg'))
    expect(drawn).toEqual([{ width: 2000, height: 1000 }])
    expect(encoded).toEqual([{ type: 'image/jpeg', quality: 0.85 }])
    expect(out.type).toBe('image/jpeg')
  })

  it('a portrait photo is bounded by its height', async () => {
    bitmap = { width: 1500, height: 4000 }
    await downscale(file('tall.png', 'image/png'), 2000)
    expect(drawn).toEqual([{ width: 750, height: 2000 }])
  })

  it('an image that already fits is sent as it is', async () => {
    bitmap = { width: 1200, height: 800 }
    const original = file('small.gif', 'image/gif')
    expect(await downscale(original)).toBe(original)
    expect(drawn).toEqual([])
  })

  it('a PNG with transparency stays PNG while it is under 5 MB', async () => {
    bitmap = { width: 2400, height: 1200 }
    alpha = 0
    expect((await downscale(file('ui.png', 'image/png'))).type).toBe('image/png')
    pngSize = 6 * 1024 * 1024
    expect((await downscale(file('ui.png', 'image/png'))).type).toBe('image/jpeg')
    // An opaque PNG is re-encoded as JPEG.
    alpha = 255
    expect((await downscale(file('ui.png', 'image/png'))).type).toBe('image/jpeg')
  })

  it('a type the shim does not take is re-encoded even when it fits', async () => {
    bitmap = { width: 800, height: 600 }
    expect((await downscale(file('scan.bmp', 'image/bmp'))).type).toBe('image/jpeg')
  })

  it('a HEIC this browser cannot decode is refused with what to pick instead', async () => {
    bitmap = new Error('decode')
    await expect(downscale(file('IMG_0001.HEIC', 'image/heic'))).rejects.toThrow(HEIC_REFUSED)
    await expect(downscale(file('IMG_0001.heic', ''))).rejects.toThrow(HEIC_REFUSED)
    await expect(downscale(file('broken.png', 'image/png'))).rejects.toThrow(NOT_THIS_KIND)
  })
})
