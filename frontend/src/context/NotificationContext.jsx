import React, { createContext, useCallback, useContext, useEffect, useState } from 'react'
import client from '../api/client'
import { useAuth } from './AuthContext'

const NotificationContext = createContext(null)

// Previously, the sidebar's unread badge (Layout.jsx) and the Notification
// Centre page each fetched notifications independently. Marking something
// read or clearing it on the page didn't touch the badge's own state, so
// the badge count only ever caught up on its next 30-second poll - which
// looked like "notifications not clearing" even though the action had
// actually worked. Centralising the list + unread count here, with every
// mutating action updating this single shared state immediately, fixes that.
export function NotificationProvider({ children }) {
  const { user } = useAuth()
  const [notifications, setNotifications] = useState([])
  const [loading, setLoading] = useState(true)

  const refresh = useCallback(() => {
    if (!user) return
    return client.get('/notifications').then((res) => {
      // Guard the shape: an unexpected payload must never become `undefined`
      // state, because `notifications.filter` below runs on every render and
      // would take down the whole app tree.
      setNotifications(Array.isArray(res.data?.notifications) ? res.data.notifications : [])
    }).catch(() => {}).finally(() => setLoading(false))
  }, [user])

  useEffect(() => {
    if (!user) {
      setNotifications([])
      return
    }
    refresh()
    const interval = setInterval(refresh, 30000)
    return () => clearInterval(interval)
  }, [user, refresh])

  const markRead = async (id) => {
    setNotifications((prev) => prev.map((n) => (n.id === id ? { ...n, is_read: true } : n)))
    try {
      await client.patch(`/notifications/${id}/read`)
    } catch {
      refresh() // resync on failure rather than leaving optimistic state wrong
    }
  }

  const dismiss = async (id) => {
    setNotifications((prev) => prev.filter((n) => n.id !== id))
    try {
      await client.delete(`/notifications/${id}`)
    } catch {
      refresh()
    }
  }

  const clearAll = async () => {
    const previous = notifications
    setNotifications([])
    try {
      await client.delete('/notifications/clear-all')
    } catch {
      setNotifications(previous)
    }
  }

  const markAllRead = async () => {
    setNotifications((prev) => prev.map((n) => ({ ...n, is_read: true })))
    try {
      await client.patch('/notifications/read-all')
    } catch {
      refresh()
    }
  }

  const unreadCount = notifications.filter((n) => !n.is_read).length

  return (
    <NotificationContext.Provider value={{ notifications, unreadCount, loading, refresh, markRead, dismiss, clearAll, markAllRead }}>
      {children}
    </NotificationContext.Provider>
  )
}

export function useNotifications() {
  return useContext(NotificationContext)
}
