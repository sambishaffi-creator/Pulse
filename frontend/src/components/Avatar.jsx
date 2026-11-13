import React from 'react'
import { API_URL } from '../api/client'

// Deterministic colour per name, so the same person's initials-avatar looks
// the same everywhere without needing to store a colour anywhere.
const PALETTE = ['#F5A623', '#1A2947', '#64748B', '#2E9E5B', '#D64545', '#7C5CBF', '#0E7C86']

function colorForName(name) {
  if (!name) return PALETTE[0]
  let hash = 0
  for (let i = 0; i < name.length; i++) hash = name.charCodeAt(i) + ((hash << 5) - hash)
  return PALETTE[Math.abs(hash) % PALETTE.length]
}

function initialsForName(name) {
  if (!name) return '?'
  const parts = name.trim().split(/\s+/)
  const first = parts[0]?.[0] || ''
  const last = parts.length > 1 ? parts[parts.length - 1]?.[0] : ''
  return (first + last).toUpperCase()
}

// size in px. profilePicture is the relative path returned by the API,
// e.g. "/avatars/<uuid>.jpg", or null/undefined if the user has no photo.
export default function Avatar({ name, profilePicture, size = 40, onClick }) {
  const dimension = `${size}px`
  const commonStyle = {
    width: dimension,
    height: dimension,
    borderRadius: '50%',
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'center',
    flexShrink: 0,
    cursor: onClick ? 'pointer' : 'default',
    overflow: 'hidden',
  }

  if (profilePicture) {
    return (
      <img
        src={/^https?:\/\//i.test(profilePicture) ? profilePicture : `${API_URL}${profilePicture}`}   // cloud avatars are full URLs
        alt={name || 'Profile'}
        style={{ ...commonStyle, objectFit: 'cover', border: '1px solid #E2E8F0' }}
        onClick={onClick}
      />
    )
  }

  return (
    <div
      style={{
        ...commonStyle,
        background: colorForName(name),
        color: '#FFFFFF',
        fontWeight: 700,
        fontSize: Math.max(12, size * 0.38),
      }}
      onClick={onClick}
      title={name}
    >
      {initialsForName(name)}
    </div>
  )
}
