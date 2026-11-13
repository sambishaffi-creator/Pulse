import React from 'react'
import { parseServerTime } from '../../utils/serverTime'
import { PageHeader, Spinner, EmptyState } from '../../components/UI'
import { useNotifications } from '../../context/NotificationContext'
import { useToast } from '../../context/ToastContext'

const ICONS = { reminder: '⏰', quiz_unlock: '📝', mastery_drop: '⚠️', system: '📢', upload_complete: '📚', session_reminder: '◷', session_missed: '↺', subscription: '◆', account: '◉' }

export default function Notifications() {
  const { notifications, loading, markRead, dismiss, clearAll, markAllRead } = useNotifications()
  const { showToast } = useToast()

  const handleClearAll = async () => {
    await clearAll()
    showToast('All notifications cleared.', 'success')
  }

  const handleMarkAllRead = async () => {
    await markAllRead()
    showToast('All marked as read.', 'success')
  }

  return (
    <>
      <PageHeader title="Notification Centre" actions={
        <div className="flex-gap">
          <button className="btn btn-outline btn-sm" onClick={handleMarkAllRead}>Mark All Read</button>
          <button className="btn btn-outline btn-sm" onClick={handleClearAll}>Clear All</button>
        </div>
      } />
      <div className="page-body">
        <div className="card">
          {loading ? <Spinner /> : notifications.length === 0 ? <EmptyState message="No notifications yet." /> : (
            notifications.map((n) => (
              <div key={n.id} className="flex-between mb-16" style={{ borderBottom: '1px solid var(--border)', paddingBottom: 12, opacity: n.is_read ? 0.6 : 1 }}>
                <div className="flex-gap">
                  <span>{ICONS[n.type] || '🔔'}</span>
                  <div>
                    <div style={{ fontSize: 13.5 }}>{n.message}</div>
                    <div className="text-sm text-slate">{parseServerTime(n.created_at).toLocaleString()}</div>
                  </div>
                </div>
                <div className="flex-gap">
                  {!n.is_read && <button className="btn btn-outline btn-sm" onClick={() => markRead(n.id)}>Mark read</button>}
                  <button className="btn btn-outline btn-sm" onClick={() => dismiss(n.id)}>Dismiss</button>
                </div>
              </div>
            ))
          )}
        </div>
      </div>
    </>
  )
}
