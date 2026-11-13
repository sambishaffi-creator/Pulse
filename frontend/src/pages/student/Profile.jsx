import React, { useRef, useState } from 'react'
import client from '../../api/client'
import { PageHeader } from '../../components/UI'
import Avatar from '../../components/Avatar'
import DeviceSessions from '../../components/DeviceSessions'
import { useAuth } from '../../context/AuthContext'
import { useToast, extractErrorMessage } from '../../context/ToastContext'

export default function Profile() {
  const { user, refreshUser, logout } = useAuth()
  const { showToast } = useToast()
  const [name, setName] = useState(user?.name || '')
  const [hours, setHours] = useState(user?.study_hours_per_day || 2)
  const [notifEnabled, setNotifEnabled] = useState(user?.notifications_enabled ?? true)
  const [timerEnabled, setTimerEnabled] = useState(user?.study_timer_enabled ?? true)
  const [maxSession, setMaxSession] = useState(user?.max_study_session_minutes ?? 45)
  const [emailPrefs, setEmailPrefs] = useState(user?.email_preferences || { study_reminders:true, quiz_reminders:true, promotional:false, product_announcements:true, progress_summaries:true })
  const [saving, setSaving] = useState(false)
  const [avatarUploading, setAvatarUploading] = useState(false)
  const fileInputRef = useRef(null)

  const [pwForm, setPwForm] = useState({ current_password: '', new_password: '', confirm: '' })
  const [pwSaving, setPwSaving] = useState(false)

  const handleAvatarClick = () => fileInputRef.current?.click()

  const handleAvatarChange = async (e) => {
    const file = e.target.files[0]
    if (!file) return
    if (file.size > 5 * 1024 * 1024) {
      showToast('Image must be under 5MB.', 'error')
      return
    }
    setAvatarUploading(true)
    const formData = new FormData()
    formData.append('file', file)
    try {
      await client.post('/profile/avatar', formData, { headers: { 'Content-Type': 'multipart/form-data' } })
      await refreshUser()
      showToast('Profile photo updated.', 'success')
    } catch (err) {
      showToast(extractErrorMessage(err, 'Could not upload that image.'), 'error')
    } finally {
      setAvatarUploading(false)
      e.target.value = ''
    }
  }

  const handleRemoveAvatar = async () => {
    try {
      await client.delete('/profile/avatar')
      await refreshUser()
      showToast('Profile photo removed.', 'success')
    } catch (err) {
      showToast(extractErrorMessage(err), 'error')
    }
  }

  const handleProfileSave = async (e) => {
    e.preventDefault()
    setSaving(true)
    try {
      await client.put('/profile', { name, study_hours_per_day: hours, notifications_enabled: notifEnabled, study_timer_enabled: timerEnabled, max_study_session_minutes: maxSession, email_preferences: emailPrefs })
      await refreshUser()
      showToast('Profile updated.', 'success')
    } catch (err) {
      showToast(extractErrorMessage(err), 'error')
    } finally {
      setSaving(false)
    }
  }

  const handlePasswordChange = async (e) => {
    e.preventDefault()
    if (pwForm.new_password !== pwForm.confirm) {
      showToast('New passwords do not match.', 'error')
      return
    }
    setPwSaving(true)
    try {
      await client.put('/profile/password', {
        current_password: pwForm.current_password,
        new_password: pwForm.new_password,
      })
      showToast('Password changed.', 'success')
      setPwForm({ current_password: '', new_password: '', confirm: '' })
    } catch (err) {
      showToast(extractErrorMessage(err), 'error')
    } finally {
      setPwSaving(false)
    }
  }

  const handleDeactivate = async () => {
    if (!window.confirm('Are you sure you want to deactivate your account?')) return
    try {
      await client.post('/profile/deactivate')
      showToast('Account deactivated.', 'success')
      logout()
    } catch (err) {
      showToast(extractErrorMessage(err), 'error')
    }
  }

  return (
    <>
      <PageHeader title="Profile & Settings" />
      <div className="page-body">
        <div className="grid grid-2">
          <div className="card">
            <h3 className="card-title">Personal Details</h3>
            <div className="flex-gap mb-24" style={{ alignItems: 'center' }}>
              <Avatar name={user?.name} profilePicture={user?.profile_picture} size={72} onClick={handleAvatarClick} />
              <div>
                <input
                  ref={fileInputRef}
                  type="file"
                  accept="image/jpeg,image/png,image/webp"
                  style={{ display: 'none' }}
                  onChange={handleAvatarChange}
                />
                <div className="flex-gap">
                  <button type="button" className="btn btn-outline btn-sm" onClick={handleAvatarClick} disabled={avatarUploading}>
                    {avatarUploading ? 'Uploading...' : user?.profile_picture ? 'Change Photo' : 'Upload Photo'}
                  </button>
                  {user?.profile_picture && (
                    <button type="button" className="btn btn-outline btn-sm" onClick={handleRemoveAvatar}>Remove</button>
                  )}
                </div>
                <p className="text-sm text-slate mt-8">JPG, PNG, or WebP, up to 5MB. Cropped to a square automatically.</p>
              </div>
            </div>
            <form onSubmit={handleProfileSave}>
              <div className="field">
                <label htmlFor="profile-1">Full name</label>
                <input id="profile-1" value={name} onChange={(e) => setName(e.target.value)} />
              </div>
              <div className="field">
                <label htmlFor="profile-2">Email</label>
                <input id="profile-2" value={user?.email} disabled />
              </div>
              <div className="field">
                <label htmlFor="profile-3">Available study hours per day</label>
                <input id="profile-3" type="number" min="0.5" max="16" step="0.5" value={hours} onChange={(e) => setHours(e.target.value)} />
              </div>
              <div className="field"><label htmlFor="profile-4">Maximum study session length</label><input id="profile-4" type="number" min="20" max="180" step="5" value={maxSession} onChange={(e) => setMaxSession(e.target.value)} /><p className="hint-text">Smart scheduling will not create a session longer than this setting.</p></div>
              <div className="field"><label style={{ display: 'flex', alignItems: 'center', gap: 8 }}><input type="checkbox" style={{ width: 'auto' }} checked={notifEnabled} onChange={(e) => setNotifEnabled(e.target.checked)} />Enable in-app notifications</label></div>
              <div className="field"><label style={{ display: 'flex', alignItems: 'center', gap: 8 }}><input type="checkbox" style={{ width: 'auto' }} checked={timerEnabled} onChange={(e) => setTimerEnabled(e.target.checked)} />Show study-session countdown timer</label><p className="hint-text">Your actual study time is still recorded when the timer UI is hidden.</p></div>
              <div className="field" style={{ borderTop:'1px solid var(--border)', paddingTop:16, marginTop:16 }}><label>Email notifications</label>
                {[["study_reminders","Study-session reminders"],["quiz_reminders","Quiz reminders"],["product_announcements","Product/system announcements"],["progress_summaries","Progress summaries"],["promotional","Promotional emails"]].map(([key,label])=><label key={key} style={{display:'flex',alignItems:'center',gap:8,marginTop:8,fontWeight:400}}><input type="checkbox" style={{width:'auto'}} checked={!!emailPrefs[key]} onChange={e=>setEmailPrefs({...emailPrefs,[key]:e.target.checked})}/>{label}</label>)}
                <p className="hint-text">Security, verification, password-reset, payment and mandatory account emails cannot be disabled.</p></div>
              <button className="btn btn-primary" disabled={saving}>{saving ? 'Saving...' : 'Save Changes'}</button>
            </form>
          </div>

          <DeviceSessions />

          <div className="card">
            <h3 className="card-title">Change Password</h3>
            <form onSubmit={handlePasswordChange}>
              <div className="field">
                <label htmlFor="profile-5">Current password</label>
                <input id="profile-5" type="password" required value={pwForm.current_password} onChange={(e) => setPwForm({ ...pwForm, current_password: e.target.value })} />
              </div>
              <div className="field">
                <label htmlFor="profile-6">New password</label>
                <input id="profile-6" type="password" required value={pwForm.new_password} onChange={(e) => setPwForm({ ...pwForm, new_password: e.target.value })} />
              </div>
              <div className="field">
                <label htmlFor="profile-7">Confirm new password</label>
                <input id="profile-7" type="password" required value={pwForm.confirm} onChange={(e) => setPwForm({ ...pwForm, confirm: e.target.value })} />
              </div>
              <button className="btn btn-primary" disabled={pwSaving}>{pwSaving ? 'Updating...' : 'Change Password'}</button>
            </form>

            {!user?.is_protected && (
              <div className="mt-24" style={{ borderTop: '1px solid var(--border)', paddingTop: 16 }}>
                <h4 style={{ fontSize: 13.5, marginBottom: 8 }}>Danger Zone</h4>
                <button className="btn btn-danger btn-sm" onClick={handleDeactivate}>Deactivate my account</button>
              </div>
            )}
          </div>
        </div>
      </div>
    </>
  )
}
