import React, { useEffect, useState } from 'react'
import StudyPulseLogo from '../components/StudyPulseLogo'
import { Link } from 'react-router-dom'
import { useAuth } from '../context/AuthContext'

const features = [
  ['◈','Adaptive planning','Your timetable responds to mastery, exam pressure and the hours you actually have.'],
  ['◷','Focused sessions','Every session has a clear clock, allocated material and measurable study time.'],
  ['✓','Practice that stays hidden','Generated questions remain private until a quiz begins.'],
  ['⌁','Progress analytics','See study time, quiz performance, completion and topic-level progress in one place.'],
]

export default function Landing() {
  const { user } = useAuth()
  const [visible, setVisible] = useState(false)
  useEffect(() => { const t=setTimeout(()=>setVisible(true),80); const nodes=[...document.querySelectorAll('.reveal')]; const io=new IntersectionObserver(entries=>entries.forEach(e=>{if(e.isIntersecting){e.target.classList.add('in-view');io.unobserve(e.target)}}),{threshold:.12}); nodes.forEach(n=>io.observe(n)); return ()=>{clearTimeout(t);io.disconnect()} }, [])
  return <main className="landing">
    <nav className="landing-nav"><StudyPulseLogo variant="auto" /><div className="landing-links"><a href="#features">Features</a><a href="#how">How it works</a><a href="#install">Install</a>{user ? <Link className="btn btn-primary btn-sm" to="/">Open dashboard</Link> : <><Link to="/login" className="nav-login">Log in</Link><Link to="/register" className="btn btn-primary btn-sm">Get started</Link></>}</div></nav>
    <section className={`landing-hero ${visible?'is-visible':''}`}>
      <div className="hero-orb orb-a"/><div className="hero-orb orb-b"/>
      <div className="hero-copy"><div className="eyebrow"><span/> Adaptive study, built around you</div><h1>Your goals.<br/><span>Our pulse.</span></h1><p>StudyPulse turns your available time, course material and learning progress into a focused study rhythm — plan, study, practice, improve.</p><div className="hero-actions">{user ? <Link to="/" className="btn btn-primary btn-lg">Open StudyPulse →</Link> : <><Link to="/register" className="btn btn-primary btn-lg">Start studying →</Link><Link to="/login" className="btn btn-outline btn-lg">I already have an account</Link></>}</div><div className="hero-trust"><span>✓ Exact availability</span><span>✓ Session timer</span><span>✓ Hidden quizzes</span><span>✓ PWA installable</span></div></div>
      <div className="hero-visual"><div className="hero-dashboard"><div className="mini-top"><span className="mini-brand">〽 StudyPulse</span><span>Today · Wed</span></div><div className="mini-welcome">Good evening 👋<strong>Keep your momentum.</strong></div><div className="mini-stats"><div><span>Study time</span><b>1h 15m</b><i>+12%</i></div><div><span>Quiz accuracy</span><b>78%</b><i>+8%</i></div><div><span>Streak</span><b>4 days</b><i>Keep going</i></div></div><div className="mini-plan"><div className="mini-title">Today's study plan <small>View all →</small></div>{['Mathematics · 7:00 PM — 8:00 PM','English · 8:30 PM — 9:30 PM','Biology · 10:00 PM — 11:00 PM'].map((x,i)=><div className="mini-row" key={x}><span className={`mini-dot d${i}`}/><span>{x}</span><button>{i===0?'Start':'View'}</button></div>)}</div></div><div className="float-card float-focus"><span>◷</span><b>59:42</b><small>Focused study</small></div><div className="float-card float-pulse"><span>✦</span><b>+12%</b><small>Weekly progress</small></div></div>
    </section>
    <section id="features" className="landing-section"><div className="section-heading"><div className="eyebrow"><span/> Built for the full study loop</div><h2>Less guesswork.<br/><em>More momentum.</em></h2><p>StudyPulse connects planning, study sessions, practice and performance into one continuous learning loop.</p></div><div className="feature-grid">{features.map(([icon,title,desc],i)=><article className="feature-card reveal" style={{'--delay':`${i*80}ms`}} key={title}><div className="feature-icon">{icon}</div><h3>{title}</h3><p>{desc}</p><span className="feature-arrow">↗</span></article>)}</div></section>
    <section id="how" className="landing-section loop-section"><div><div className="eyebrow"><span/> The StudyPulse loop</div><h2>Study → Test →<br/><em>Adjust → Repeat.</em></h2><p>Instead of locking you into a timetable forever, StudyPulse uses what happens in your sessions and quizzes to shape the next plan.</p></div><div className="loop-steps">{['Plan','Focus','Practice','Improve'].map((x,i)=><div className="loop-step" key={x}><strong>0{i+1}</strong><span>{x}</span><p>{['Set your availability and priorities.','Study the material assigned to this session.','Take the quiz when the session ends.','Use your results to refresh the plan.'][i]}</p></div>)}</div></section>
    <section id="install" className="install-landing"><div><div className="eyebrow"><span/> One app, your devices</div><h2>Take your study rhythm<br/><em>with you.</em></h2><p>StudyPulse is designed as an installable web app for phones, tablets and PCs. Your account and data stay synchronized through the same service.</p></div><div className="device-stack"><div className="device phone">StudyPulse<br/><small>My Study Plan</small></div><div className="device laptop">〽 StudyPulse<br/><small>Dashboard · Analytics · Quizzes</small></div></div></section>
    <footer className="landing-footer"><StudyPulseLogo size="sm" /><span>Smarter study. Better rhythm.</span><a href="/privacy">Privacy policy</a><span>© {new Date().getFullYear()} StudyPulse</span></footer>
  </main>
}
