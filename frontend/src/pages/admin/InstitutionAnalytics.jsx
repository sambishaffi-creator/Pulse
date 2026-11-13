import React,{useEffect,useState} from 'react'
import client from '../../api/client'
export default function InstitutionAnalytics(){
 const [d,setD]=useState(null);const [e,setE]=useState('')
 const load=()=>client.get('/intelligence/institution/dashboard').then(r=>setD(r.data)).catch(x=>setE(x.response?.data?.error||'Could not load institution analytics'))
 useEffect(()=>{load()},[])
 return <div className="page"><div className="page-title"><div><h1>Institution Intelligence</h1><p>Aggregated academic and engagement signals for institutional oversight.</p></div><button className="btn btn-primary" onClick={load}>Refresh</button></div>
 {e&&<div className="alert alert-danger">{e}</div>}
 {d&&<div className="stat-grid"><section className="card"><h3>Active students</h3><strong style={{fontSize:30}}>{d.students}</strong></section><section className="card"><h3>Completed sessions</h3><strong style={{fontSize:30}}>{d.completed_sessions}</strong></section><section className="card"><h3>Average mastery</h3><strong style={{fontSize:30}}>{d.average_mastery}%</strong></section><section className="card"><h3>High-risk students</h3><strong style={{fontSize:30}}>{d.at_risk_students}</strong></section></div>}
 <section className="card"><h3>Privacy model</h3><p>Institution metrics are aggregated. Individual student records remain governed by role-based access and should only be exposed where the institution has a legitimate academic need.</p></section></div>
}
