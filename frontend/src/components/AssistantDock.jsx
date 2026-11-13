import React, { useState } from 'react'
import { useAuth } from '../context/AuthContext'

const systemReplies = {
  'How do I upload notes?': 'Open Units & Topics, choose a topic, then select Upload Notes. Supported academic formats are PDF, DOC, DOCX, PPT, PPTX and TXT.',
  'Where is my timetable?': 'Use Study Timetable in the sidebar. Your timetable uses your exact availability windows when they are configured.',
  'How do I start a quiz?': 'Complete a study session first when a session is scheduled, then use Start Quiz. Generated questions stay hidden until the quiz starts.',
  'How do I report a problem?': 'Open Report an Issue from the sidebar, describe the problem, select the affected feature, and optionally attach a screenshot.',
}

export default function AssistantDock() {
  const { user } = useAuth()
  const [active, setActive] = useState(null)
  const [more, setMore] = useState(false)
  const toggleMore = () => { const next = !more; setMore(next); document.documentElement.dataset.dock = next ? 'open' : 'closed' }
  const [message, setMessage] = useState('')
  const [reply, setReply] = useState('')
  const toggle = (name) => setActive((v) => v === name ? null : name)
  const askSystem = () => setReply(systemReplies[message] || 'Choose one of the common system questions above. The support assistant in this build is focused on navigating StudyPulse.')
  return (
    <>
      {active && <section className="assistant-panel" role="dialog" aria-label={active === 'study' ? 'Study assistant' : 'StudyPulse support chatbot'}>
        <div className="assistant-header"><div><strong>{active === 'study' ? 'Study Assistant' : 'StudyPulse Support'}</strong><span>{active === 'study' ? 'Study guidance interface' : 'System help'}</span></div><button className="icon-button" onClick={() => setActive(null)} aria-label="Close assistant">×</button></div>
        {active === 'study' ? <>
          <div className="assistant-bubble">Hi {user?.name?.split(' ')[0] || 'there'} 👋. The Study Assistant interface is ready for the future advanced learning service. Academic AI assistance is not enabled in this build.</div>
          <div className="assistant-actions"><button onClick={() => setReply('Premium study assistance will use your current topic, performance and allocated material when that service is enabled.')}>Explain this feature</button><button onClick={() => setReply('Your adaptive plan is driven by availability, mastery, exam proximity and difficulty in the current rule-based build.')}>How adaptation works</button></div>
          {reply && <div className="assistant-bubble muted">{reply}</div>}
        </> : <>
          <div className="assistant-bubble">Ask about using StudyPulse. This assistant handles system navigation questions.</div>
          <div className="assistant-actions">{Object.keys(systemReplies).map((q) => <button key={q} onClick={() => {setMessage(q); setReply(systemReplies[q])}}>{q}</button>)}</div>
          <div className="assistant-compose"><input value={message} onChange={(e)=>setMessage(e.target.value)} placeholder="Ask a system question…" onKeyDown={(e)=>e.key==='Enter'&&askSystem()}/><button onClick={askSystem} aria-label="Send">→</button></div>
          {reply && <div className="assistant-bubble muted">{reply}</div>}
        </>}
      </section>}
      <div className="assistant-dock">
        <button className={`floating-assistant ${active==='study'?'selected':''}`} onClick={() => toggle('study')} aria-label="Open Study Assistant">✦</button>
        <button className={`floating-chat ${active==='support'?'selected':''}`} onClick={() => toggle('support')} aria-label="Open StudyPulse Support chatbot">◌</button>
        {/* Phones only (see CSS): the extra round buttons stay tucked away until this is tapped. */}
        <button className="dock-toggle" aria-expanded={more} aria-label={more ? 'Hide extra tools' : 'Show more tools'} onClick={toggleMore}>{more ? '×' : '⋯'}</button>
      </div>
    </>
  )
}
