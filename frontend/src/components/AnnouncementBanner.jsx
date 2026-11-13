import React, { useEffect, useState } from 'react'
import client from '../api/client'

const SEVERITY = {
  info: { cls: 'announcement-info', icon: 'ℹ️', role: 'status' },
  warning: { cls: 'announcement-warning', icon: '⚠️', role: 'status' },
  critical: { cls: 'announcement-critical', icon: '🛑', role: 'alert' },
}

// Announcements a user has manually dismissed this session are hidden
// again until the page reloads, via sessionStorage (not localStorage) -
// so a critical notice still resurfaces on the next visit rather than
// being silenced forever by one dismiss click.
function getDismissed() {
  try {
    return JSON.parse(sessionStorage.getItem('sp_dismissed_announcements') || '[]')
  } catch {
    return []
  }
}
function setDismissed(ids) {
  sessionStorage.setItem('sp_dismissed_announcements', JSON.stringify(ids))
}

export default function AnnouncementBanner() {
  const [announcements, setAnnouncements] = useState([])
  const [dismissed, setDismissedState] = useState(getDismissed())

  useEffect(() => {
    const load = () => {
      client.get('/announcements/active').then((res) => {
        setAnnouncements(res.data.announcements)
      }).catch(() => {})
    }
    load()
    const interval = setInterval(load, 60000)
    return () => clearInterval(interval)
  }, [])

  const dismiss = (id) => {
    const next = [...dismissed, id]
    setDismissedState(next)
    setDismissed(next)
  }

  const visible = announcements.filter((a) => !dismissed.includes(a.id))
  if (visible.length === 0) return null

  return (
    <div>
      {visible.map((a) => {
        const sev = SEVERITY[a.severity] || SEVERITY.info
        return (
          <div key={a.id} className={`announcement ${sev.cls}`} role={sev.role}>
            <span>
              <span style={{ marginRight: 8 }} aria-hidden="true">{sev.icon}</span>
              <strong>{a.title}:</strong> {a.message}
            </span>
            <button type="button" className="announcement-close" aria-label={`Dismiss announcement: ${a.title}`} onClick={() => dismiss(a.id)}>
              &times;
            </button>
          </div>
        )
      })}
    </div>
  )
}
