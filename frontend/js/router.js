/**
 * Hash router: #/employees/42?tab=documents
 * Hash URLs need no server configuration - the backend only serves index.html.
 *
 * Route: { path: '/employees/:id', page: async (main, params, query) => cleanupFn?, auth: true,
 *          module: 'employees', action: 'view', roles: ['admin'] }
 */
const routes = []
let current = { cleanup: null }

export function addRoute(route) {
  const keys = []
  const pattern = new RegExp('^' + route.path.replace(/:[^/]+/g, (m) => { keys.push(m.slice(1)); return '([^/]+)' }) + '/?$')
  routes.push({ ...route, pattern, keys })
}

export function parseHash() {
  const raw = window.location.hash.replace(/^#/, '') || '/'
  const [path, qs = ''] = raw.split('?')
  return { path, query: Object.fromEntries(new URLSearchParams(qs)) }
}

export function match(path) {
  for (const r of routes) {
    const m = path.match(r.pattern)
    if (m) return { route: r, params: Object.fromEntries(r.keys.map((k, i) => [k, decodeURIComponent(m[i + 1])])) }
  }
  return null
}

export const navigate = (to) => { window.location.hash = to.startsWith('#') ? to : `#${to}` }

/** Replace the query string of the current route without re-rendering. */
export function setQuery(query) {
  const { path } = parseHash()
  const qs = new URLSearchParams(Object.entries(query).filter(([, v]) => v !== '' && v != null && v !== 'all')).toString()
  history.replaceState(null, '', `#${path}${qs ? `?${qs}` : ''}`)
}

export function runCleanup() {
  try { current.cleanup?.() } catch { /* ignore */ }
  current.cleanup = null
}
export const setCleanup = (fn) => { current.cleanup = fn }
