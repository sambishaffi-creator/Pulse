import React,{useEffect,useState} from 'react'
import client from '../../api/client'

const pct=(v)=>v==null?'–':`${Math.round(v*100)}%`

function PilotEvidence(){
 const [s,setS]=useState(null);const [err,setErr]=useState('')
 useEffect(()=>{client.get('/pilot/admin/summary').then(r=>setS(r.data)).catch(()=>setErr('Pilot evidence could not be loaded.'))},[])
 const download=async()=>{const r=await client.get('/pilot/admin/export.csv',{responseType:'blob'});const url=URL.createObjectURL(r.data);const a=document.createElement('a');a.href=url;a.download='studypulse-pilot-anonymised.csv';a.click();URL.revokeObjectURL(url)}
 if(err)return <section className="card"><h3>Learning-impact pilot</h3><p>{err}</p></section>
 if(!s||!s.prediction||!s.risk_check)return null
 return <section className="card"><div style={{display:'flex',justifyContent:'space-between',gap:12,flexWrap:'wrap'}}><div><h3>Learning-impact pilot</h3><p>Does StudyPulse predict real results, and does it help? Only students who consented are counted; names and emails are never exported.</p></div><button className="btn btn-outline" onClick={download}>Download anonymised CSV</button></div>
  <div className="stat-grid">
   <div><small>Participants</small><strong style={{fontSize:26,display:'block'}}>{s.participants}</strong></div>
   <div><small>Exam results</small><strong style={{fontSize:26,display:'block'}}>{s.exam_results}</strong></div>
   <div><small>Correlation, readiness vs exam</small><strong style={{fontSize:26,display:'block'}}>{s.prediction.correlation_readiness_vs_exam??'–'}</strong></div>
   <div><small>Mean absolute error</small><strong style={{fontSize:26,display:'block'}}>{s.prediction.mean_absolute_error??'–'}</strong></div>
   <div><small>Range coverage (aim ≈ 95%)</small><strong style={{fontSize:26,display:'block'}}>{pct(s.prediction.range_coverage)}</strong></div>
   <div><small>High-risk who scored below {s.pass_mark}%</small><strong style={{fontSize:26,display:'block'}}>{pct(s.risk_check.high_risk_who_scored_below_pass_mark)}</strong></div>
  </div>
  {s.comparison?.result&&<p>Group comparison: StudyPulse group <strong>{s.comparison.result.mean_a}%</strong> (n={s.comparison.result.n_a}) vs comparison <strong>{s.comparison.result.mean_b}%</strong> (n={s.comparison.result.n_b}); difference {s.comparison.result.difference} points, 95% interval {s.comparison.result.ci_low} to {s.comparison.result.ci_high}.</p>}
  <p><a href="/admin/pilot">Manage participants and comparison scores</a></p>
  {s.threshold_calibration?<p>Best mastery threshold from the data: <strong>{s.threshold_calibration.threshold}%</strong> (current {s.current_threshold}%, n={s.threshold_calibration.n}, Youden J {s.threshold_calibration.j}).</p>:<p>Threshold calibration needs at least 10 results with both passes and fails. Current threshold: {s.current_threshold}%.</p>}
  <ul>{(s.caveats||[]).map(c=><li key={c}>{c}</li>)}</ul></section>
}

export default function InstitutionAnalytics(){
 const [d,setD]=useState(null);const [e,setE]=useState('')
 const load=()=>client.get('/intelligence/institution/dashboard').then(r=>setD(r.data)).catch(x=>setE(x.response?.data?.error||'Could not load institution analytics'))
 useEffect(()=>{load()},[])
 return <div className="page"><div className="page-title"><div><h1>Institution Intelligence</h1><p>Aggregated academic and engagement signals for institutional oversight.</p></div><button className="btn btn-primary" onClick={load}>Refresh</button></div>
 {e&&<div className="alert alert-danger">{e}</div>}
 {d&&<div className="stat-grid"><section className="card"><h3>Active students</h3><strong style={{fontSize:30}}>{d.students}</strong></section><section className="card"><h3>Completed sessions</h3><strong style={{fontSize:30}}>{d.completed_sessions}</strong></section><section className="card"><h3>Average mastery</h3><strong style={{fontSize:30}}>{d.average_mastery}%</strong></section><section className="card"><h3>High-risk students</h3><strong style={{fontSize:30}}>{d.at_risk_students}</strong></section></div>}
 <PilotEvidence/>
 <section className="card"><h3>Privacy model</h3><p>Institution metrics are aggregated. Individual student records remain governed by role-based access and should only be exposed where the institution has a legitimate academic need.</p></section></div>
}
