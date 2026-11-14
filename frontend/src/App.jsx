import React from 'react'
import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom'
import { AuthProvider, useAuth } from './context/AuthContext'
import { ToastProvider } from './context/ToastContext'
import { NotificationProvider } from './context/NotificationContext'
import { ThemeProvider } from './context/ThemeContext'
import { AccessibilityProvider } from './context/AccessibilityContext'
import ProtectedRoute from './components/ProtectedRoute'
import PrivacyPolicy from './pages/PrivacyPolicy'
import PrivacyData from './pages/student/PrivacyData'
import QuestionBank from './pages/student/QuestionBank'
import PilotAdmin from './pages/admin/PilotAdmin'
import ErrorBoundary from './components/ErrorBoundary'
import Layout from './components/Layout'
import Landing from './pages/Landing'
import Login from './pages/Login'
import Register from './pages/Register'
import ForgotPassword from './pages/ForgotPassword'
import ResetPassword from './pages/ResetPassword'
import VerifyEmail from './pages/VerifyEmail'
import Dashboard from './pages/student/Dashboard'
import Semesters from './pages/student/Semesters'
import UnitsTopics from './pages/student/UnitsTopics'
import NotesUpload from './pages/student/NotesUpload'
import Quiz from './pages/student/Quiz'
import Timetable from './pages/student/Timetable'
import StudySession from './pages/student/StudySession'
import Availability from './pages/student/Availability'
import Analytics from './pages/student/Analytics'
import Reports from './pages/student/Reports'
import Notifications from './pages/student/Notifications'
import Profile from './pages/student/Profile'
import ReportIssue from './pages/student/ReportIssue'
import Payments from './pages/student/Payments'
import IntelligenceHub from './pages/student/IntelligenceHub'
import DecisionEngine from './pages/student/DecisionEngine'
import ExamLab from './pages/student/ExamLab'
import Copilot from './pages/student/Copilot'
import PaymentReview from './pages/admin/PaymentReview'
import AdminDashboard from './pages/admin/AdminDashboard'
import StudentManagement from './pages/admin/StudentManagement'
import ContentModeration from './pages/admin/ContentModeration'
import AIReviewQueue from './pages/admin/AIReviewQueue'
import Announcements from './pages/admin/Announcements'
import SystemHealth from './pages/admin/SystemHealth'
import IssueReports from './pages/admin/IssueReports'
import InstitutionAnalytics from './pages/admin/InstitutionAnalytics'
import SuperAdminDashboard from './pages/superadmin/SuperAdminDashboard'
import UserManagement from './pages/superadmin/UserManagement'
import AuditLog from './pages/superadmin/AuditLog'
import Monitor from './pages/superadmin/Monitor'
import Configuration from './pages/superadmin/Configuration'
import Maintenance from './pages/superadmin/Maintenance'
import SubscriptionManagement from './pages/superadmin/SubscriptionManagement'
import PaymentSummary from './pages/superadmin/PaymentSummary'

function HomeRedirect() { const { user } = useAuth(); if (user?.role === 'superadmin') return <SuperAdminDashboard/>; if (user?.role === 'admin') return <AdminDashboard/>; return <Dashboard/> }
function RootGate() { const { user } = useAuth(); return user ? <ProtectedRoute><Layout><HomeRedirect/></Layout></ProtectedRoute> : <Landing/> }

export default function App() {
  return <ErrorBoundary><ThemeProvider><AccessibilityProvider><AuthProvider><ToastProvider><NotificationProvider><BrowserRouter><Routes>
    <Route path="/" element={<RootGate/>}/><Route path="/login" element={<Login/>}/><Route path="/register" element={<Register/>}/><Route path="/forgot-password" element={<ForgotPassword/>}/><Route path="/reset-password" element={<ResetPassword/>}/><Route path="/verify-email" element={<VerifyEmail/>}/><Route path="/privacy" element={<PrivacyPolicy/>}/>
    <Route element={<ProtectedRoute><Layout/></ProtectedRoute>}>
      <Route path="/profile" element={<Profile/>}/><Route path="/notifications" element={<Notifications/>}/>
      <Route path="/semesters" element={<ProtectedRoute roles={['student']}><Semesters/></ProtectedRoute>}/><Route path="/units" element={<ProtectedRoute roles={['student']}><UnitsTopics/></ProtectedRoute>}/>
      <Route path="/topics/:topicId/notes" element={<ProtectedRoute roles={['student']}><NotesUpload/></ProtectedRoute>}/><Route path="/topics/:topicId/quiz" element={<ProtectedRoute roles={['student']}><Quiz/></ProtectedRoute>}/>
      <Route path="/timetable" element={<ProtectedRoute roles={['student']}><Timetable/></ProtectedRoute>}/><Route path="/schedule/:entryId/session" element={<ProtectedRoute roles={['student']}><StudySession/></ProtectedRoute>}/><Route path="/availability" element={<ProtectedRoute roles={['student']}><Availability/></ProtectedRoute>}/>
      <Route path="/analytics" element={<ProtectedRoute roles={['student']}><Analytics/></ProtectedRoute>}/><Route path="/reports" element={<ProtectedRoute roles={['student']}><Reports/></ProtectedRoute>}/><Route path="/issues" element={<ProtectedRoute roles={['student']}><ReportIssue/></ProtectedRoute>}/><Route path="/payments" element={<ProtectedRoute roles={['student']}><Payments/></ProtectedRoute>}/><Route path="/intelligence" element={<ProtectedRoute roles={['student']}><IntelligenceHub/></ProtectedRoute>}/><Route path="/decision-engine" element={<ProtectedRoute roles={['student']}><DecisionEngine/></ProtectedRoute>}/>
      <Route path="/exam-lab" element={<ProtectedRoute roles={['student']}><ExamLab/></ProtectedRoute>}/><Route path="/copilot" element={<ProtectedRoute roles={['student']}><Copilot/></ProtectedRoute>}/><Route path="/privacy-data" element={<ProtectedRoute roles={['student']}><PrivacyData/></ProtectedRoute>}/><Route path="/question-bank" element={<ProtectedRoute roles={['student']}><QuestionBank/></ProtectedRoute>}/><Route path="/admin/pilot" element={<ProtectedRoute roles={['admin','superadmin']}><PilotAdmin/></ProtectedRoute>}/>
      <Route path="/admin/payments" element={<ProtectedRoute roles={['admin','superadmin']}><PaymentReview/></ProtectedRoute>}/><Route path="/admin" element={<ProtectedRoute roles={['admin','superadmin']}><AdminDashboard/></ProtectedRoute>}/><Route path="/admin/students" element={<ProtectedRoute roles={['admin','superadmin']}><StudentManagement/></ProtectedRoute>}/><Route path="/admin/content" element={<ProtectedRoute roles={['admin','superadmin']}><ContentModeration/></ProtectedRoute>}/><Route path="/admin/ai-review" element={<ProtectedRoute roles={['admin','superadmin']}><AIReviewQueue/></ProtectedRoute>}/><Route path="/admin/announcements" element={<ProtectedRoute roles={['admin','superadmin']}><Announcements/></ProtectedRoute>}/><Route path="/admin/system-health" element={<ProtectedRoute roles={['admin','superadmin']}><SystemHealth/></ProtectedRoute>}/><Route path="/admin/issues" element={<ProtectedRoute roles={['admin','superadmin']}><IssueReports/></ProtectedRoute>}/><Route path="/admin/intelligence" element={<ProtectedRoute roles={['admin','superadmin']}><InstitutionAnalytics/></ProtectedRoute>}/>
      <Route path="/superadmin" element={<ProtectedRoute roles={['superadmin']}><SuperAdminDashboard/></ProtectedRoute>}/><Route path="/superadmin/payments" element={<ProtectedRoute roles={['superadmin']}><PaymentSummary/></ProtectedRoute>}/><Route path="/superadmin/users" element={<ProtectedRoute roles={['superadmin']}><UserManagement/></ProtectedRoute>}/><Route path="/superadmin/subscriptions" element={<ProtectedRoute roles={['superadmin']}><SubscriptionManagement/></ProtectedRoute>}/><Route path="/superadmin/audit-log" element={<ProtectedRoute roles={['superadmin']}><AuditLog/></ProtectedRoute>}/><Route path="/superadmin/monitor" element={<ProtectedRoute roles={['superadmin']}><Monitor/></ProtectedRoute>}/><Route path="/superadmin/configuration" element={<ProtectedRoute roles={['superadmin']}><Configuration/></ProtectedRoute>}/><Route path="/superadmin/maintenance" element={<ProtectedRoute roles={['superadmin']}><Maintenance/></ProtectedRoute>}/>
    </Route><Route path="*" element={<Navigate to="/" replace/>}/>
  </Routes></BrowserRouter></NotificationProvider></ToastProvider></AuthProvider></AccessibilityProvider></ThemeProvider></ErrorBoundary>
}
