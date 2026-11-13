// Shrinks a big phone photo in the browser BEFORE it is sent, so a student on mobile data uploads 300 KB instead of
// 6 MB. Only photos (JPEG/PNG) over ~1.5 MB are touched; anything else, or any failure, sends the original file.
const MAX_SIDE = 2600        // an A4 page at this size is still sharp enough to read (and to OCR)
const MIN_BYTES = 1.5 * 1024 * 1024

export async function compressImage(file) {
  try {
    if (!file || !/^image\/(jpeg|png)$/.test(file.type) || file.size < MIN_BYTES) return file
    if (typeof createImageBitmap !== 'function' || typeof document === 'undefined') return file
    const bitmap = await createImageBitmap(file, { imageOrientation: 'from-image' })
    const scale = Math.min(1, MAX_SIDE / Math.max(bitmap.width, bitmap.height))
    const canvas = document.createElement('canvas')
    canvas.width = Math.round(bitmap.width * scale)
    canvas.height = Math.round(bitmap.height * scale)
    const ctx = canvas.getContext('2d')
    if (!ctx) return file
    ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, canvas.width, canvas.height)   // PNG transparency becomes white paper
    ctx.drawImage(bitmap, 0, 0, canvas.width, canvas.height)
    if (bitmap.close) bitmap.close()
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, 'image/jpeg', 0.82))
    if (!blob || blob.size > file.size * 0.9) return file                    // not worth it
    return new File([blob], file.name.replace(/\.(png|jpe?g)$/i, '') + '.jpg', { type: 'image/jpeg', lastModified: file.lastModified })
  } catch {
    return file
  }
}
