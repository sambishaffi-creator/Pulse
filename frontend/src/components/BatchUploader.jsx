import React, { useState } from 'react'
import client from '../api/client'
import { useToast, extractErrorMessage } from '../context/ToastContext'
import { compressImage } from '../utils/compressImage'

export const MAX_FILES = 10
const ACCEPT = '.pdf,.doc,.docx,.ppt,.pptx,.txt,.md,.markdown,.rtf,.csv,.xls,.xlsx,.ods,.odt,.html,.htm,.epub,.jpg,.jpeg,.png'
const mb = (n) => (n / 1048576 >= 0.1 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`)
const ICON = { waiting: '○', uploading: '⏳', done: '✓', error: '✗', skipped: '–' }

// Uploads one or several files to a topic, one after another, through the normal upload endpoint (so every file gets the
// same checks and limits). `kind="past_paper"` marks them as past exam papers for the Exam Lab.
export default function BatchUploader({ topicId, kind = 'study_document', examYear = '', title, hint, onUploaded }) {
  const { showToast } = useToast()
  const [items, setItems] = useState([])
  const [running, setRunning] = useState(false)

  const pick = (e) => {
    const picked = [...(e.target.files || [])]
    if (picked.length > MAX_FILES) showToast(`Choose up to ${MAX_FILES} files at a time. The first ${MAX_FILES} were kept.`, 'error')
    setItems(picked.slice(0, MAX_FILES).map((file, i) => ({ id: `${i}-${file.name}`, file, status: 'waiting', note: '' })))
    e.target.value = ''
  }
  const patch = (index, change) => setItems((list) => list.map((it, i) => (i === index ? { ...it, ...change } : it)))

  const run = async (e) => {
    e.preventDefault()
    if (running || !items.length) return
    setRunning(true)
    let stopReason = ''
    let uploaded = 0
    for (let i = 0; i < items.length; i += 1) {
      if (stopReason) { patch(i, { status: 'skipped', note: stopReason }); continue }
      patch(i, { status: 'uploading', note: '' })
      try {
        const file = await compressImage(items[i].file)
        const fd = new FormData()
        fd.append('file', file)
        fd.append('kind', kind)
        if (items.length > 1) fd.append('batch', '1')      // one summary notification instead of one email per file
        if (kind === 'past_paper' && examYear) fd.append('exam_year', examYear)
        const r = await client.post(`/topics/${topicId}/upload`, fd, { headers: { 'Content-Type': 'multipart/form-data' }, timeout: 90000 })
        const c = r.data?.compression
        const saved = c?.compressed ? `compressed ${mb(c.original)} → ${mb(c.stored)}` : (file !== items[i].file ? `shrunk ${mb(items[i].file.size)} → ${mb(file.size)} before sending` : '')
        patch(i, { status: 'done', note: saved }); uploaded += 1
      } catch (err) {
        const d = err?.response?.data
        if (d?.upgrade_required) { stopReason = 'Not uploaded: free upload limit reached. Upgrade to add more.'; patch(i, { status: 'error', note: 'Free upload limit reached. Upgrade to add more.' }) }
        else if (err?.response?.status === 429) { stopReason = 'Not uploaded: too many uploads this hour. Try again later.'; patch(i, { status: 'error', note: 'Too many uploads this hour.' }) }
        else patch(i, { status: 'error', note: extractErrorMessage(err) })
      }
    }
    setRunning(false)
    if (uploaded) { showToast(`${uploaded} file${uploaded > 1 ? 's' : ''} uploaded. Processing has started.`, 'success'); if (onUploaded) onUploaded() }
  }

  const waiting = items.filter((it) => it.status === 'waiting').length
  return (
    <form onSubmit={run}>
      <div className="dropzone">
        <input type="file" multiple accept={ACCEPT} onChange={pick} disabled={running} aria-label={title || 'Choose files'} />
        <strong>{items.length ? `${items.length} file${items.length > 1 ? 's' : ''} chosen` : (title || 'Choose one or more files')}</strong>
        <span>{hint || `Up to ${MAX_FILES} files · 20MB each · photos are shrunk automatically`}</span>
      </div>
      {items.length > 0 && (
        <ul className="upload-list" aria-live="polite" style={{ listStyle: 'none', padding: 0, margin: '10px 0' }}>
          {items.map((it) => (
            <li key={it.id} className="upload-item"><div><strong>{ICON[it.status]} {it.file.name}</strong><span>{mb(it.file.size)}{it.note ? ` · ${it.note}` : ''}</span></div></li>
          ))}
        </ul>
      )}
      <button className="btn btn-primary" disabled={running || !waiting}>{running ? 'Uploading…' : (items.length && !waiting) ? 'All done' : items.length > 1 ? `Upload ${waiting || items.length} files` : 'Upload & process'}</button>
    </form>
  )
}
