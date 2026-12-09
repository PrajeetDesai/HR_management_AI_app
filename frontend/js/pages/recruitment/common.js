/** Shared helpers for the recruitment screens: permissions, labels, badges and cached lookups. */
import { api } from '../../api.js'
import { auth } from '../../auth.js'
import { html } from '../../dom.js'
import { formatCurrency } from '../../format.js'
import { badge, pageHeader, subnav } from '../../ui.js'

export const R = '/recruitment'
/** can('update') - recruitment module permission for the signed-in user. */
export const can = (action = 'view') => auth.can('recruitment', action)

export const links = [
  { href: '#/recruitment', label: 'Jobs', icon: 'briefcase-business' },
  { href: '#/recruitment/candidates', label: 'Candidates', icon: 'users' },
  { href: '#/recruitment/pipeline', label: 'Pipeline', icon: 'kanban' },
  { href: '#/recruitment/vendors', label: 'Vendors', icon: 'building-2' },
]

/** Page header + the recruitment sub-navigation. */
export const heading = (title, desc, actions = '', active = '#/recruitment') =>
  html`${pageHeader(title, desc, actions)}${subnav(links, active, 'Recruitment')}`

// ---- Stages, statuses and labels ------------------------------------------------
export const STAGES = [
  { id: 'applied', label: 'Applied', tone: 'info', dot: 'dot-c1' },
  { id: 'screened', label: 'Screened', tone: 'default', dot: 'dot-c2' },
  { id: 'interview', label: 'Interview', tone: 'warning', dot: 'dot-c3' },
  { id: 'offer', label: 'Offer', tone: 'secondary', dot: 'dot-c4' },
  { id: 'joined', label: 'Joined', tone: 'success' },
  { id: 'rejected', label: 'Rejected', tone: 'danger' },
]
const stageMeta = (id) => STAGES.find((s) => s.id === id) || { label: id, tone: 'outline' }
export const stageLabel = (id) => stageMeta(id).label
export const stageBadge = (id) => badge(stageMeta(id).label, stageMeta(id).tone, { dot: true })

const JOB_STATUS = { draft: ['Draft', 'outline'], pending_approval: ['Pending approval', 'warning'], open: ['Open', 'success'],
  on_hold: ['On hold', 'secondary'], closed: ['Closed', 'secondary'], rejected: ['Rejected', 'danger'] }
export const jobStatusBadge = (s) => badge(...(JOB_STATUS[s] || [s, 'outline']), { dot: true })

const OFFER_STATUS = { draft: ['Draft', 'outline'], pending_approval: ['Awaiting approval', 'warning'], approved: ['Approved', 'info'],
  rejected: ['Not approved', 'danger'], sent: ['Sent to candidate', 'default'], accepted: ['Accepted', 'success'],
  declined: ['Declined', 'danger'], withdrawn: ['Withdrawn', 'secondary'] }
export const offerStatusBadge = (s) => badge(...(OFFER_STATUS[s] || [s, 'outline']), { dot: true })

export const SOURCES = { manual: 'Added by HR', resume_upload: 'Resume upload', job_portal: 'Job portal', vendor: 'Vendor', referral: 'Referral' }
export const MODES = { video: 'Video call', in_person: 'In person', phone: 'Phone' }
export const RECOMMENDATIONS = { strong_yes: ['Strong yes', 'success'], yes: ['Yes', 'success'], no: ['No', 'danger'], strong_no: ['Strong no', 'danger'] }
export const recommendationBadge = (r) => badge(...(RECOMMENDATIONS[r] || [r, 'outline']))
export const RATING_AREAS = [
  { id: 'technical', label: 'Technical skills' },
  { id: 'communication', label: 'Communication' },
  { id: 'problem_solving', label: 'Problem solving' },
  { id: 'culture_fit', label: 'Team & culture fit' },
]

// ---- Formatting -------------------------------------------------------------------
export const money = (v) => formatCurrency(v)
export function budget(min, max) {
  if (min == null && max == null) return 'Not set'
  if (min != null && max != null) return `${money(min)} – ${money(max)}`
  return min != null ? `From ${money(min)}` : `Up to ${money(max)}`
}
export const years = (v) => (v == null ? '—' : `${Number(v).toLocaleString('en-IN', { maximumFractionDigits: 1 })} yrs`)
export function experienceRange(min, max) {
  if (max != null && max > 0) return `${min || 0}–${max} years`
  return min ? `${min}+ years` : 'Freshers welcome'
}
export const splitList = (s) => String(s || '').split(',').map((x) => x.trim()).filter(Boolean)
export const numOrNull = (v) => (v === '' || v == null ? null : Number(v))
export const firstName = (name = '') => name.split(/\s+/)[0] || name

/** Value for <input type="datetime-local"> in the browser's time zone. */
export function toLocalInput(iso) {
  const d = new Date(iso)
  const pad = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`
}
/** "2026-12-03T10:30" (local) -> "2026-12-03T10:30:00+05:30" so the API knows the time zone. */
export function withOffset(localValue) {
  const d = new Date(localValue)
  if (Number.isNaN(d.getTime())) return null
  const off = -d.getTimezoneOffset()
  const pad = (n) => String(Math.floor(Math.abs(n))).padStart(2, '0')
  return `${localValue.length === 16 ? `${localValue}:00` : localValue}${off >= 0 ? '+' : '-'}${pad(off / 60)}:${pad(off % 60)}`
}

// ---- Cached lookups (one request per page view is plenty) ------------------------------
const cache = new Map()
function cached(key, loader, ttl = 30000) {
  const hit = cache.get(key)
  if (hit && Date.now() - hit.at < ttl) return hit.promise
  const promise = loader().catch((err) => { cache.delete(key); throw err })
  cache.set(key, { at: Date.now(), promise })
  return promise
}
export const clearLookups = () => cache.clear()
auth.onChange(clearLookups) // never reuse one user's lookups for the next sign-in
/** Users who can be hiring managers or panelists. */
export const recruiters = () => cached('users', () => api.get(`${R}/users`))
export const skillNames = () => cached('skills', async () => (await api.get(`${R}/skills`)).map((s) => s.name))
export const vendorList = () => cached('vendors', () => api.get(`${R}/vendors`))
export const openJobs = () => cached('openJobs', async () => (await api.get(`${R}/jobs`, { status: 'open', page_size: 100 })).items)
export const departments = () => cached('departments', async () => (await api.get('/lookups')).departments || [])
