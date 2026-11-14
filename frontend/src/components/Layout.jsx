import React, { useState } from 'react'
import StudyPulseLogo from './StudyPulseLogo'
import MaintenanceNotice from './MaintenanceNotice'
import { NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom'
import { useAuth } from '../context/AuthContext'
import { useNotifications } from '../context/NotificationContext'
import Avatar from './Avatar'
import AnnouncementBanner from './AnnouncementBanner'
import ThemeToggle from './ThemeToggle'
import AccessibilityPanel from './AccessibilityPanel'
import AssistantDock from './AssistantDock'
import InstallPrompt from './InstallPrompt'

const STUDENT_LINKS = [
  {to:'/',label:'Home',icon:'⌂',end:true},{to:'/semesters',label:'Semesters',icon:'◫'},{to:'/units',label:'Units & Topics',icon:'▦'},
  {to:'/timetable',label:'Study Timetable',icon:'◷'},{to:'/availability',label:'My Availability',icon:'◌'},{to:'/analytics',label:'Analytics',icon:'⌁'},{to:'/intelligence',label:'Intelligence Hub',icon:'✦'},{to:'/exam-lab',label:'Exam Lab',icon:'✎'},{to:'/copilot',label:'Study Copilot',icon:'✧'},
  {to:'/reports',label:'Reports',icon:'▤'},{to:'/payments',label:'Subscription',icon:'◆'},{to:'/issues',label:'Report an Issue',icon:'?'},{to:'/notifications',label:'Notifications',icon:'♢'},{to:'/question-bank',label:'Question Bank',icon:'❓'},{to:'/privacy-data',label:'Privacy & Data',icon:'⛨'},{to:'/profile',label:'Profile & Settings',icon:'⚙',}
]
const ADMIN_LINKS = [
  {to:'/admin',label:'Admin Dashboard',icon:'◈',end:true},{to:'/admin/students',label:'Student Accounts',icon:'♙'},{to:'/admin/content',label:'Content Moderation',icon:'▤'},
  {to:'/admin/issues',label:'Issue Reports',icon:'?'},{to:'/admin/payments',label:'Payment Review',icon:'$'},{to:'/admin/intelligence',label:'Institution Intelligence',icon:'✦'},{to:'/admin/pilot',label:'Pilot management',icon:'⚗'},{to:'/admin/announcements',label:'Announcements',icon:'◉'},{to:'/admin/system-health',label:'System Health',icon:'♥'},{to:'/notifications',label:'Notifications',icon:'♢'},{to:'/profile',label:'Profile',icon:'⚙'}
]
const SUPERADMIN_LINKS = [
  {to:'/superadmin',label:'Overview',icon:'◈',end:true},{to:'/superadmin/users',label:'Users & Admins',icon:'♙'},{to:'/superadmin/subscriptions',label:'Subscriptions',icon:'◆'},{to:'/superadmin/payments',label:'Payments',icon:'₭'},
  {to:'/superadmin/monitor',label:'Monitor',icon:'⌁'},{to:'/superadmin/configuration',label:'Configuration',icon:'⚙'},{to:'/superadmin/maintenance',label:'Maintenance',icon:'⚒'},{to:'/superadmin/audit-log',label:'Audit Log',icon:'▤'},
  {to:'/admin/content',label:'Content Moderation',icon:'▦'},{to:'/admin/issues',label:'Issue Reports',icon:'?'},{to:'/admin/payments',label:'Payment Review',icon:'$'},{to:'/admin/intelligence',label:'Institution Intelligence',icon:'✦'},{to:'/admin/pilot',label:'Pilot management',icon:'⚗'},{to:'/admin/announcements',label:'Announcements',icon:'◉'},{to:'/notifications',label:'Notifications',icon:'♢'},{to:'/profile',label:'Profile',icon:'⚙'}
]

export default function Layout({ children }) {
  const { user, logout } = useAuth(); const { unreadCount } = useNotifications(); const navigate = useNavigate(); const location = useLocation()
  const [collapsed,setCollapsed]=useState(()=>localStorage.getItem('sp_sidebar')==='1'); const [mobileOpen,setMobileOpen]=useState(false)
  const links=user?.role==='superadmin'?SUPERADMIN_LINKS:user?.role==='admin'?ADMIN_LINKS:STUDENT_LINKS
  const toggle=()=>{setCollapsed(v=>{const n=!v;localStorage.setItem('sp_sidebar',n?'1':'0');return n})}
  const handleLogout=()=>{logout();navigate('/login')}
  return <div className={`app-shell ${collapsed?'sidebar-collapsed':''}`}>
    <div className={`mobile-overlay ${mobileOpen?'show':''}`} onClick={()=>setMobileOpen(false)}/>
    <aside className={`sidebar ${mobileOpen?'mobile-open':''}`}>
      <div className="sidebar-brand"><StudyPulseLogo tagline /><button className="collapse-btn" onClick={toggle} aria-label={collapsed?'Expand sidebar':'Collapse sidebar'}>{collapsed?'›':'‹'}</button></div>
      <nav className="sidebar-nav">{links.map(link=><NavLink key={link.to} to={link.to} end={link.end} onClick={()=>setMobileOpen(false)} className={({isActive})=>'nav-link '+(isActive?'active':'')} title={collapsed?link.label:undefined}><span className="nav-icon">{link.icon}</span><span className="nav-label">{link.label}</span>{link.to==='/notifications'&&unreadCount>0&&<b className="nav-count">{unreadCount}</b>}</NavLink>)}</nav>
      <div className="sidebar-footer"><div className="sidebar-user"><Avatar name={user?.name} profilePicture={user?.profile_picture} size={36}/><div className="nav-label"><strong>{user?.name}</strong><small>{user?.role}</small></div></div><div className="theme-row nav-label"><span>Appearance</span><ThemeToggle/></div><button className="btn btn-sidebar nav-label" onClick={handleLogout}>Log out</button></div>
    </aside>
    <div className="main-content">
      <header className="app-header"><button className="mobile-menu" onClick={()=>setMobileOpen(true)} aria-label="Open navigation">☰</button><StudyPulseLogo variant="icon" size="sm" className="header-logo" /><div className="header-search"><span>⌕</span><input placeholder="Search units, topics, features…"/><kbd>⌘ K</kbd></div><div className="header-actions"><button className="install-top" onClick={()=>window.dispatchEvent(new Event('sp:install'))}>Install app</button><NavLink to="/notifications" className="header-icon" aria-label="Notifications">♢{unreadCount>0&&<b>{unreadCount}</b>}</NavLink><ThemeToggle/><button className="header-profile" onClick={()=>navigate('/profile')}><Avatar name={user?.name} profilePicture={user?.profile_picture} size={34}/><span><strong>{user?.name}</strong><small>{user?.role}</small></span></button></div></header>
      <MaintenanceNotice/><AnnouncementBanner/>
      <div className="route-view" key={location.pathname}>{children || <Outlet/>}</div>
    </div>
    <AssistantDock/><AccessibilityPanel/><InstallPrompt/>
  </div>
}
