import React, { useEffect } from 'react'
import { describe, it, expect, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import ErrorBoundary from '../components/ErrorBoundary'

describe('ErrorBoundary', () => {
  it('shows a recovery screen instead of a blank page when a child throws', () => {
    const Boom = () => { throw new Error('kaboom') }
    const spy = vi.spyOn(console, 'error').mockImplementation(() => {})
    render(<ErrorBoundary><Boom /></ErrorBoundary>)
    expect(screen.getByRole('alert')).toHaveTextContent(/something went wrong/i)
    expect(screen.getByRole('button', { name: /reload/i })).toBeInTheDocument()
    spy.mockRestore()
  })

  it('renders children untouched when nothing throws', () => {
    render(<ErrorBoundary><p>fine</p></ErrorBoundary>)
    expect(screen.getByText('fine')).toBeInTheDocument()
  })
})

describe('effect cleanup contract', () => {
  it('a promise-returning effect body is not treated as a cleanup function', () => {
    // Documents why pages use useEffect(() => { load() }, []): returning the
    // promise makes React call it as a cleanup on unmount -> TypeError.
    const load = () => Promise.resolve()
    const Good = () => { useEffect(() => { load() }, []); return null }
    const { unmount } = render(<Good />)
    expect(() => unmount()).not.toThrow()
  })

  it('no page passes a bare function reference straight to useEffect', async () => {
    const files = import.meta.glob('../**/*.jsx', { query: '?raw', import: 'default', eager: true })
    const offenders = Object.entries(files)
      .filter(([path]) => !path.includes('/test/'))
      .filter(([, src]) => /useEffect\(\s*[A-Za-z_]\w*\s*,/.test(src))
      .map(([path]) => path)
    expect(offenders).toEqual([])
  })
})
