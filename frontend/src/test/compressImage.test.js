import { describe, it, expect } from 'vitest'
import { compressImage } from '../utils/compressImage'

describe('compressImage', () => {
  it('hands back documents and small photos untouched', async () => {
    const pdf = new File(['x'], 'a.pdf', { type: 'application/pdf' })
    expect(await compressImage(pdf)).toBe(pdf)
    const small = new File([new Uint8Array(1000)], 'p.jpg', { type: 'image/jpeg' })
    expect(await compressImage(small)).toBe(small)
  })
  it('never fails an upload: if the browser cannot shrink it, the original is sent', async () => {
    const big = new File([new Uint8Array(2 * 1024 * 1024)], 'big.jpg', { type: 'image/jpeg' })
    expect(await compressImage(big)).toBe(big)                     // jsdom has no createImageBitmap
  })
})
