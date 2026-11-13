import React, { useState } from 'react'
import { useAccessibility } from '../context/AccessibilityContext'

export default function AccessibilityPanel() {
  const { prefs, update, reset } = useAccessibility()
  const [open, setOpen] = useState(false)
  return (
    <div className="accessibility-widget">
      {open && <section className="accessibility-panel" role="dialog" aria-label="Accessibility settings">
        <div className="panel-heading"><div><strong>Accessibility</strong><span>Make StudyPulse easier to use</span></div><button className="icon-button" onClick={() => setOpen(false)} aria-label="Close accessibility settings">×</button></div>
        <div className="access-group"><span>Text size</span><div className="segmented" role="group" aria-label="Text size"><button className={prefs.fontScale==='small'?'active':''} onClick={() => update({fontScale:'small'})}>A−</button><button className={prefs.fontScale==='normal'?'active':''} onClick={() => update({fontScale:'normal'})}>A</button><button className={prefs.fontScale==='large'?'active':''} onClick={() => update({fontScale:'large'})}>A+</button><button className={prefs.fontScale==='xlarge'?'active':''} onClick={() => update({fontScale:'xlarge'})}>A++</button></div></div>
        <label className="setting-row"><span>High contrast</span><input type="checkbox" checked={prefs.highContrast} onChange={(e) => update({highContrast:e.target.checked})}/></label>
        <label className="setting-row"><span>Reduce motion</span><input type="checkbox" checked={prefs.reduceMotion} onChange={(e) => update({reduceMotion:e.target.checked})}/></label>
        <button className="btn btn-ghost btn-block" onClick={reset}>Reset to defaults</button>
      </section>}
      <button className="floating-accessibility" onClick={() => setOpen((v) => !v)} aria-label="Open accessibility settings" aria-expanded={open}>Aa</button>
    </div>
  )
}
