/**
 * Light / dark / system theme.
 * - Applied as data-theme on <html> (see css/tokens.css).
 * - Cached in localStorage so the right theme paints before login (theme-init.js).
 * - Saved per user on the server once signed in (PATCH /auth/me/preferences).
 */
import { api } from './api.js'

const KEY = 'hrms-theme'
const media = window.matchMedia('(prefers-color-scheme: dark)')
let signedIn = false

function stored() {
  try { return localStorage.getItem(KEY) || 'system' } catch { return 'system' }
}
function store(value) {
  try { localStorage.setItem(KEY, value) } catch { /* private mode */ }
}

export const theme = {
  value: stored(),

  resolved() {
    return this.value === 'system' ? (media.matches ? 'dark' : 'light') : this.value
  },

  apply() {
    document.documentElement.dataset.theme = this.resolved()
    document.dispatchEvent(new CustomEvent('themechange', { detail: this.resolved() }))
  },

  set(value) {
    this.value = value
    store(value)
    this.apply()
    if (signedIn) api.patch('/auth/me/preferences', { theme_preference: value }).catch(() => {})
  },

  /** Called by auth after sign-in/sign-out. */
  syncFromUser(user) {
    signedIn = Boolean(user)
    if (user?.theme_preference) {
      this.value = user.theme_preference
      store(this.value)
      this.apply()
    }
  },
}

media.addEventListener('change', () => theme.value === 'system' && theme.apply())
