import React,{useEffect}from'react'
import PulseLoader from './PulseLoader'
export function PageHeader({title,actions}){return <div className="topbar"><div><div className="topbar-title">{title}</div></div><div className="topbar-actions">{actions}</div></div>}
export function StatCard({label,value,sub}){return <div className="card"><div className="stat-value">{value}</div><div className="stat-label">{label}</div>{sub&&<div className="text-sm text-slate mt-8">{sub}</div>}</div>}
export function ProgressBar({value}){const pct=Math.max(0,Math.min(100,value||0));return <div className="progress-track" role="progressbar" aria-valuenow={pct} aria-valuemin="0" aria-valuemax="100"><div className="progress-fill" style={{width:`${pct}%`}}/></div>}
export function DifficultyBadge({level}){const cls=level==='High'?'badge-high':level==='Medium'?'badge-medium':'badge-low';return <span className={`badge-pill ${cls}`}>{level}</span>}
export function Modal({title,onClose,children,width}){useEffect(()=>{const h=e=>e.key==='Escape'&&onClose();document.addEventListener('keydown',h);return()=>document.removeEventListener('keydown',h)},[onClose]);return <div className="modal-backdrop" onMouseDown={onClose}><div className="modal" style={width?{maxWidth:width}:{}} role="dialog" aria-modal="true" aria-label={title} onMouseDown={e=>e.stopPropagation()}><div className="flex-between mb-16"><h3 style={{margin:0}}>{title}</h3><button className="icon-button" onClick={onClose} aria-label="Close">×</button></div>{children}</div></div>}
export function EmptyState({message,action}){return <div className="empty-state"><p>{message}</p>{action}</div>}
export function Spinner(){return <div className="loading-state" role="status" aria-live="polite"><PulseLoader/>Loading…</div>}
