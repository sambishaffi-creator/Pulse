import React, { createContext, useContext, useEffect, useState } from 'react'
import client from '../api/client'

const AuthContext = createContext(null)

export function AuthProvider({ children }) {
  const [user, setUser] = useState(() => {
    const stored = localStorage.getItem('sp_user')
    try { return stored ? JSON.parse(stored) : null } catch { return null }
  })
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    client.get('/auth/me')
      .then((res) => {
        setUser(res.data.user)
        localStorage.setItem('sp_user', JSON.stringify(res.data.user))
      })
      .catch(() => {
        localStorage.removeItem('sp_user')
        setUser(null)
      })
      .finally(() => setLoading(false))
  }, [])

  const login = async (email, password) => {
    const res = await client.post('/auth/login', { email, password })
    localStorage.setItem('sp_user', JSON.stringify(res.data.user))
    setUser(res.data.user)
    return res.data.user
  }

  const register = async (name, email, password) => {
    return client.post('/auth/register', { name, email, password })
  }

  const logout = async () => {
    try { await client.post('/auth/logout') } catch {}
    localStorage.removeItem('sp_user')
    setUser(null)
  }

  const refreshUser = async () => {
    const res = await client.get('/auth/me')
    setUser(res.data.user)
    localStorage.setItem('sp_user', JSON.stringify(res.data.user))
  }

  return (
    <AuthContext.Provider value={{ user, loading, login, register, logout, refreshUser }}>
      {children}
    </AuthContext.Provider>
  )
}

export function useAuth() {
  return useContext(AuthContext)
}
