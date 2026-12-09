/**
 * API client (fetch).
 *
 * - The access token lives only in memory (never localStorage) and is sent
 *   as `Authorization: Bearer`.
 * - The refresh token is an httpOnly cookie the browser sends to /auth/*.
 * - On a 401 we refresh once (parallel calls share one refresh) and retry.
 *   If refresh fails, the session-expired handler signs the user out.
 * - Every error is an ApiError with a friendly `.message`; server errors also show the reference ID of the log entry.
 */
const BASE = '/api/v1'
let accessToken = null
let refreshPromise = null
let onSessionExpired = () => {}

export const setAccessToken = (t) => { accessToken = t }
export const setSessionExpiredHandler = (fn) => { onSessionExpired = fn }

export class ApiError extends Error {
  constructor(message, { status = 0, code = null, fields = {}, requestId = null } = {}) {
    super(message)
    this.status = status
    this.code = code
    this.fields = fields // { fieldName: message } from 422 responses
    this.requestId = requestId
  }
}

function readCookie(name) {
  const hit = document.cookie.split('; ').find((c) => c.startsWith(`${name}=`))
  return hit ? decodeURIComponent(hit.split('=')[1]) : null
}

function headers(extra = {}, isForm = false) {
  const h = { Accept: 'application/json', ...extra }
  if (!isForm) h['Content-Type'] = 'application/json'
  if (accessToken) h.Authorization = `Bearer ${accessToken}`
  const csrf = readCookie('hrms_csrf')
  if (csrf) h['X-CSRF-Token'] = csrf
  return h
}

/** "gratuity.month_days" -> "Gratuity month days" */
function fieldName(path) {
  const words = path.split('.').filter((p) => !/^\d+$/.test(p)).join(' ').replaceAll('_', ' ')
  return words.charAt(0).toUpperCase() + words.slice(1)
}

/** An ApiError from the status and JSON of a failed answer. */
function errorFrom(status, data, fallback = 'Something went wrong. Please try again.') {
  const fields = {}
  const errors = data?.errors || []
  for (const e of errors) fields[e.field] = e.message
  let message = typeof data?.detail === 'string' ? data.detail : fallback
  if (data?.code === 'validation_error' && errors.length) { // says what is wrong even where the form can't mark the field
    message = errors.slice(0, 3).map((e) => (e.field === 'request' ? e.message : `${fieldName(e.field)}: ${e.message}`)).join(' ')
    if (errors.length > 3) message += ` And ${errors.length - 3} more.`
  }
  if (status === 429) message = data?.detail || 'Too many requests. Please wait a moment.'
  if (status >= 500 && data?.request_id) message += ` (Reference ${data.request_id})`
  return new ApiError(message, { status, code: data?.code, fields, requestId: data?.request_id })
}

async function toError(res) {
  let data = {}
  try { data = await res.json() } catch { /* non-JSON body */ }
  return errorFrom(res.status, data)
}

async function rawRequest(method, path, { body, params, isForm = false, blob = false } = {}) {
  const url = new URL(BASE + path, window.location.origin)
  for (const [k, v] of Object.entries(params || {})) {
    if (v !== undefined && v !== null && v !== '' && v !== 'all') url.searchParams.set(k, v)
  }
  let res
  try {
    res = await fetch(url, {
      method,
      credentials: 'same-origin',
      headers: headers({}, isForm),
      body: body === undefined ? undefined : isForm ? body : JSON.stringify(body),
    })
  } catch {
    throw new ApiError('Cannot reach the server. Check your connection and try again.')
  }
  noteVersion(res.headers.get('x-app-version'))
  if (!res.ok) throw await toError(res)
  if (blob) return res
  if (res.status === 204) return null
  try { return await res.json() } catch { throw new ApiError('The answer of the server could not be read. Please try again.', { status: res.status }) }
}

// The server says which version of the app it has. If that changes while this page is open (an update was
// installed and the server restarted), the page reloads at the next change of page (app.js), so nobody keeps
// working with old screens.
let appVersion = null
export let updateReady = false
function noteVersion(version) {
  if (!version) return
  if (appVersion === null) appVersion = version
  else if (version !== appVersion) updateReady = true
}

export function refreshSession() {
  if (!refreshPromise) {
    refreshPromise = rawRequest('POST', '/auth/refresh')
      .then((data) => { accessToken = data.access_token; return data })
      .finally(() => { refreshPromise = null })
  }
  return refreshPromise
}

export async function request(method, path, opts = {}) {
  try {
    return await rawRequest(method, path, opts)
  } catch (err) {
    const isAuthCall = path.startsWith('/auth/login') || path.startsWith('/auth/refresh')
    if (err.status === 401 && accessToken && !isAuthCall) {
      try {
        await refreshSession()
      } catch {
        accessToken = null
        onSessionExpired()
        throw err
      }
      return rawRequest(method, path, opts)
    }
    throw err
  }
}

export const api = {
  get: (path, params) => request('GET', path, { params }),
  post: (path, body) => request('POST', path, { body }),
  put: (path, body) => request('PUT', path, { body }),
  patch: (path, body) => request('PATCH', path, { body }),
  delete: (path) => request('DELETE', path),
  form: (path, formData) => request('POST', path, { body: formData, isForm: true }),
}

/** Download a file from the API and save it with the given name. */
export async function download(path, filename) {
  const res = await request('GET', path, { blob: true })
  const blob = await res.blob()
  const url = URL.createObjectURL(blob)
  const a = Object.assign(document.createElement('a'), { href: url, download: filename })
  document.body.appendChild(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

let reported = 0
/** Tell the server about an error in a page (at most 10 per visit), so it is in the log with a request ID. */
export function reportError(err, source = '') {
  if (!accessToken || err instanceof ApiError || reported >= 10) return
  reported += 1
  const text = (v, n) => String(v || '').slice(0, n)
  rawRequest('POST', '/client-errors', { body: { message: text(err?.message || err, 300) || 'Unknown error', page: text(window.location.hash, 200), source: text(source, 300), stack: text(err?.stack, 2000) } }).catch(() => {})
}

/** Upload with progress (fetch has no upload progress, so this uses XHR). */
export function upload(path, formData, onProgress) {
  return new Promise((resolve, reject) => {
    const send = (retried) => {
      const xhr = new XMLHttpRequest()
      xhr.open('POST', BASE + path)
      xhr.withCredentials = true
      if (accessToken) xhr.setRequestHeader('Authorization', `Bearer ${accessToken}`)
      xhr.upload.onprogress = (e) => e.lengthComputable && onProgress?.(Math.round((e.loaded / e.total) * 100))
      xhr.onerror = () => reject(new ApiError('Upload failed - check your connection.'))
      xhr.onload = async () => {
        if (xhr.status === 401 && !retried) {
          try { await refreshSession(); return send(true) } catch { onSessionExpired(); }
        }
        let data = {}
        try { data = JSON.parse(xhr.responseText) } catch { /* ignore */ }
        if (xhr.status >= 200 && xhr.status < 300) resolve(data)
        else reject(errorFrom(xhr.status, data, 'The upload failed. Please try again.'))
      }
      xhr.send(formData)
    }
    send(false)
  })
}
