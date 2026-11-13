import React, { useEffect, useState } from 'react'
export default function InstallPrompt() {
  const [event,setEvent]=useState(null); const [dismissed,setDismissed]=useState(()=>localStorage.getItem('sp_install_dismissed')==='1')
  useEffect(()=>{ const capture=e=>{e.preventDefault();window.__spInstallEvent=e;setEvent(e)}; const trigger=async()=>{const e=window.__spInstallEvent;if(e){await e.prompt();window.__spInstallEvent=null;setEvent(null)}}; window.addEventListener('beforeinstallprompt',capture);window.addEventListener('sp:install',trigger);return()=>{window.removeEventListener('beforeinstallprompt',capture);window.removeEventListener('sp:install',trigger)}},[])
  if(!event||dismissed)return null
  const install=async()=>{await event.prompt();window.__spInstallEvent=null;setEvent(null)}
  return <div className="install-banner"><div><strong>Install StudyPulse</strong><span>Keep your study plan one tap away on phone or PC.</span></div><div className="flex-gap"><button className="btn btn-primary btn-sm" onClick={install}>Install</button><button className="icon-button" onClick={()=>{localStorage.setItem('sp_install_dismissed','1');setDismissed(true)}} aria-label="Dismiss install prompt">×</button></div></div>
}
