import axios from 'axios'

const API_URL = import.meta.env.VITE_API_URL || '/api'

const client = axios.create({
  baseURL: API_URL,
  withCredentials: true,
  timeout: 20000,
  headers: { 'X-Requested-With': 'XMLHttpRequest' },
})

client.interceptors.request.use((config) => {
  // StudyPulse uses an HttpOnly JWT cookie. JavaScript cannot read the access
  // token, which limits token theft if an XSS bug ever occurs. The separate
  // CSRF cookie is intentionally readable and echoed into the request header.
  const csrf = document.cookie
    .split('; ')
    .find((row) => row.startsWith('sp_csrf='))
    ?.split('=')[1]
  if (csrf && !['get', 'head', 'options'].includes((config.method || 'get').toLowerCase())) {
    config.headers['X-CSRF-Token'] = decodeURIComponent(csrf)
  }
  return config
})

let maintenanceShown = false

client.interceptors.response.use(
  (response) => {
    if (maintenanceShown && response.config?.url && !String(response.config.url).includes('/auth/')) {   // the server is answering normally again
      maintenanceShown = false
      window.dispatchEvent(new CustomEvent('sp:maintenance', { detail: { active: false } }))
    }
    return response
  },
  (error) => {
    // The Super Administrator has switched maintenance on: tell the page, so it can explain instead of just failing.
    if (error.response?.status === 503 && error.response.data?.maintenance) {
      maintenanceShown = true
      window.dispatchEvent(new CustomEvent('sp:maintenance', { detail: { active: true, message: error.response.data.error } }))
    }
    if (error.response && error.response.status === 401) {
      localStorage.removeItem('sp_user')
      // The session probe on app start must not bounce logged-out visitors
      // away from public pages (landing, register, reset-password, ...).
      const isSessionProbe = (error.config?.url || '').endsWith('/auth/me')
      if (!isSessionProbe && !window.location.pathname.startsWith('/login')) {
        window.location.href = '/login'
      }
    }
    if (error.response && error.response.status === 403 && error.response.data?.email_verification_required) {
      if (!window.location.pathname.startsWith('/verify-email')) {
        window.location.href = '/verify-email'
      }
    }
    return Promise.reject(error)
  }
)

export default client
export { API_URL }
