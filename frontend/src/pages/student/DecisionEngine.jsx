import React,{useEffect,useState} from 'react'
import client from '../../api/client'

const Card=({title,children})=><section className="card" style={{marginBottom:16}}><div className="card-header"><h3>{title}</h3></div>{children}</section>
const TONE={high:'badge-high',critical:'badge-high',urgent:'badge-high',medium:'badge-medium',moderate:'badge-medium',low:'badge-low',safe:'badge-low'}
const Badge=({children})=><span className={`badge ${TONE[String(children).toLowerCase()]||''}`} style={{marginRight:6}}>{children}</span>

export default function DecisionEngine(){
 const [dash,setDash]=useState(null),[states,setStates]=useState([]),[debt,setDebt]=useState([]),[queue,setQueue]=useState([]),[units,setUnits]=useState([]),[loading,setLoading]=useState(true),[error,setError]=useState('')
 const load=async()=>{setLoading(true);setError('');try{const [d,s,a,q,u]=await Promise.all([client.get('/decision-engine/dashboard'),client.get('/v13/learner-state'),client.get('/v13/academic-debt'),client.get('/v13/activity-queue'),client.get('/semesters')]);setDash(d.data);setStates(s.data.states||[]);setDebt(a.data.items||[]);setQueue(q.data.activities||[]);const semesters=u.data.semesters||[];const unitResponses=await Promise.all(semesters.map(x=>client.get(`/semesters/${x.id}/units`)));setUnits(unitResponses.flatMap(x=>x.data.units||[]))}catch(e){setError(e.response?.data?.error||'Unable to load V13 decision data.')}finally{setLoading(false)}}
 useEffect(()=>{load()},[])
 if(loading)return <div className="page"><div className="page-title"><h1>V13 Decision Engine</h1><p>Building your evidence-backed academic state…</p></div></div>
 return <div className="page">
  <div className="page-title"><div><h1>V13 Academic Decision Engine</h1><p>Priority is a decision signal, not a mastery score. Every recommendation must have evidence and a reason.</p></div><button className="btn btn-primary" onClick={load}>Recalculate</button></div>
  {error&&<div className="alert alert-danger">{error}</div>}
  <div className="stat-grid">{Object.entries(dash?.priority_levels||{}).map(([k,v])=><Card key={k} title={k}><strong style={{fontSize:28}}>{v}</strong><p>current decisions</p></Card>)}</div>
  <Card title="What should I do next?">
   <div className="stack">{queue.slice(0,12).map(x=><div className="list-row" key={x.topic_id}><div><strong>{x.topic_name}</strong><small>{x.action.replaceAll('_',' ')} · {x.estimated_minutes} min</small><small>{x.why.join(' · ')||'No explanatory evidence recorded yet.'}</small></div><Badge>{x.priority} · {x.score}</Badge></div>)}</div>
  </Card>
  <Card title="Learner model">
   <div className="table-wrap"><table><thead><tr><th>Topic</th><th>Mastery</th><th>Retention</th><th>Uncertainty</th><th>Evidence</th></tr></thead><tbody>{states.slice(0,30).map(s=><tr key={s.topic_id}><td>{queue.find(q=>q.topic_id===s.topic_id)?.topic_name||`Topic ${s.topic_id}`}</td><td>{s.mastery_estimate}%</td><td>{s.retention_estimate}%</td><td>{Math.round(s.uncertainty*100)}%</td><td>{s.attempt_count}</td></tr>)}</tbody></table></div>
  </Card>
  <Card title="Academic debt"><div className="table-wrap"><table><thead><tr><th>Topic</th><th>Missed activity</th><th>Minutes</th><th>Recovery priority</th></tr></thead><tbody>{debt.filter(x=>x.status==='open').sort((a,b)=>b.recovery_priority-a.recovery_priority).slice(0,20).map(x=><tr key={x.topic_id}><td>{queue.find(q=>q.topic_id===x.topic_id)?.topic_name||`Topic ${x.topic_id}`}</td><td>{x.missed_activities}</td><td>{x.missed_minutes}</td><td><Badge>{x.recovery_priority.toFixed(1)}</Badge></td></tr>)}</tbody></table></div></Card>
  <Card title="Exam readiness & what-if"><p>Open the Exam Lab for a unit to see its readiness, model extra study time, and take a timed mock exam. Projections are estimates, not guaranteed grades.</p><div style={{display:'flex',gap:8,flexWrap:'wrap'}}>{units.map(u=><a key={u.id} className="btn btn-secondary" href={`/exam-lab?unit=${u.id}`}>{u.unit_name}</a>)}</div></Card>
 </div>
}
