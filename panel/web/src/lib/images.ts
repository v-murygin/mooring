/** Images are made small in the browser before they go to the Mac (spec P5):
 *  a long edge past 2000 px comes down to 2000, re-encoded JPEG 0.85 - or PNG
 *  when the picture has transparency and the PNG stays under 5 MB. */

/** An image is at most this large after downscaling (spec P5). */
export const MAX_IMAGE_BYTES = 5 * 1024 * 1024

/** The image types the shim takes (its magic-byte allowlist); anything else
 *  the browser can decode is re-encoded. */
export const UPLOAD_IMAGE_TYPES = ['image/png', 'image/jpeg', 'image/gif', 'image/webp']

const JPEG_QUALITY = 0.85

/** What the chip says when an iPhone photo arrives as HEIC and this browser
 *  cannot decode it. */
export const HEIC_REFUSED = 'HEIC is not supported - pick Most Compatible or a screenshot'
/** What the chip says for a file that is not an image the browser can read. */
export const NOT_THIS_KIND = 'Not this kind of file'

export function isHeic(file: File): boolean {
  return /^image\/hei[cf]/i.test(file.type) || /\.hei[cf]$/i.test(file.name)
}

/** The types that can carry an alpha channel. */
const ALPHA_TYPES = ['image/png', 'image/webp', 'image/gif']

function encode(canvas: HTMLCanvasElement, type: string, quality?: number): Promise<Blob> {
  return new Promise((resolve, reject) => {
    canvas.toBlob((blob) => (blob ? resolve(blob) : reject(new Error(NOT_THIS_KIND))), type, quality)
  })
}

function hasTransparency(ctx: CanvasRenderingContext2D, width: number, height: number): boolean {
  const data = ctx.getImageData(0, 0, width, height).data
  for (let i = 3; i < data.length; i += 4) if (data[i] < 255) return true
  return false
}

/** The image as it goes up. One that already fits (long edge within
 *  `maxEdge`, a type the shim takes, at most 5 MB) is returned as it is, so a
 *  GIF keeps its frames. Otherwise it is drawn at most `maxEdge` on its long
 *  edge and re-encoded. Rejects with `HEIC_REFUSED` for a HEIC this browser
 *  cannot decode and `NOT_THIS_KIND` for anything else it cannot. The caller
 *  checks the 5 MB limit on the answer. */
export async function downscale(file: File, maxEdge = 2000): Promise<Blob> {
  let bitmap: ImageBitmap
  try {
    bitmap = await createImageBitmap(file)
  } catch {
    throw new Error(isHeic(file) ? HEIC_REFUSED : NOT_THIS_KIND)
  }
  try {
    const long = Math.max(bitmap.width, bitmap.height)
    if (long <= maxEdge && UPLOAD_IMAGE_TYPES.includes(file.type) && file.size <= MAX_IMAGE_BYTES) {
      return file
    }
    const scale = Math.min(1, maxEdge / long)
    const width = Math.max(1, Math.round(bitmap.width * scale))
    const height = Math.max(1, Math.round(bitmap.height * scale))
    const canvas = document.createElement('canvas')
    canvas.width = width
    canvas.height = height
    const ctx = canvas.getContext('2d')
    if (!ctx) throw new Error(NOT_THIS_KIND)
    ctx.drawImage(bitmap, 0, 0, width, height)
    if (ALPHA_TYPES.includes(file.type) && hasTransparency(ctx, width, height)) {
      const png = await encode(canvas, 'image/png')
      if (png.size <= MAX_IMAGE_BYTES) return png
    }
    // JPEG has no alpha: what was transparent goes white, not black.
    ctx.globalCompositeOperation = 'destination-over'
    ctx.fillStyle = '#ffffff'
    ctx.fillRect(0, 0, width, height)
    return await encode(canvas, 'image/jpeg', JPEG_QUALITY)
  } finally {
    bitmap.close()
  }
}
