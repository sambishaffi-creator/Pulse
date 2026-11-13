import React, { createContext, useContext, useEffect, useState } from 'react'

const AccessibilityContext = createContext(null)
const DEFAULTS = { fontScale: 'normal', highContrast: false, reduceMotion: false }

function readPrefs() {
  try { return { ...DEFAULTS, ...JSON.parse(localStorage.getItem('sp_accessibility') || '{}') } } catch { return DEFAULTS }
}

export function AccessibilityProvider({ children }) {
  const [prefs, setPrefs] = useState(readPrefs)
  useEffect(() => {
    const root = document.documentElement
    root.style.setProperty('--font-scale', ({ small: '.9', normal: '1', large: '1.1', xlarge: '1.2' })[prefs.fontScale] || '1')
    root.dataset.contrast = prefs.highContrast ? 'high' : 'normal'
    root.dataset.reduceMotion = prefs.reduceMotion ? 'true' : 'false'
    localStorage.setItem('sp_accessibility', JSON.stringify(prefs))
  }, [prefs])
  const update = (patch) => setPrefs((p) => ({ ...p, ...patch }))
  const reset = () => setPrefs(DEFAULTS)
  return <AccessibilityContext.Provider value={{ prefs, update, reset }}>{children}</AccessibilityContext.Provider>
}
export function useAccessibility() { return useContext(AccessibilityContext) }
