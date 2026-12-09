/**
 * Auth state: the signed-in user and permission checks.
 * The UI hides what a role can't use; the backend still enforces every rule.
 */
import { api, refreshSession, setAccessToken, setSessionExpiredHandler } from './api.js'
import { theme } from './theme.js'

const listeners = new Set()
export const auth = {
  user: null,
  sessionExpired: false,

  onChange(fn) { listeners.add(fn); return () => listeners.delete(fn) },
  _emit() { listeners.forEach((fn) => fn(this.user)) },

  _apply(data) {
    setAccessToken(data.access_token)
    this.user = data.user
    this.sessionExpired = false
    theme.syncFromUser(data.user)
    this._emit()
  },

  _clear() {
    setAccessToken(null)
    this.user = null
    theme.syncFromUser(null)
    this._emit()
  },

  /** On page load: restore the session from the refresh cookie, if any. */
  async restore() {
    // No CSRF cookie means no session was ever started here - skip the call.
    if (!document.cookie.split('; ').some((c) => c.startsWith('hrms_csrf='))) return this._clear()
    try {
      // Ask first: a session that has ended (signed out, app restarted, expired) then leads to the sign-in page without a failed request.
      if (!(await api.get('/auth/session')).active) return this._clear()
      this._apply(await refreshSession())
    } catch { this._clear() }
  },

  async login(email, password) {
    this._apply(await api.post('/auth/login', { email, password }))
    return this.user
  },

  async logout() {
    try { await api.post('/auth/logout') } catch { /* clear locally anyway */ }
    this._clear()
  },

  async reloadUser() {
    this.user = await api.get('/auth/me')
    this._emit()
  },

  /** can('employees', 'create') */
  can(module, action = 'view') {
    const u = this.user
    return Boolean(u && (u.role === 'admin' || u.permissions?.[module]?.includes(action)))
  },

  hasRole(...roles) { return roles.includes(this.user?.role) },
}

setSessionExpiredHandler(() => {
  auth._clear()
  auth.sessionExpired = true
  window.location.hash = '#/login'
})
