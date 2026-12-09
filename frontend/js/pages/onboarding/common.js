/** Shared helpers for the onboarding screens: permissions, labels, badges and lookups. */
import { api } from '../../api.js'
import { auth } from '../../auth.js'
import { html } from '../../dom.js'
import { badge, pageHeader, subnav } from '../../ui.js'
import { choosePerson } from '../people.js'

export const O = '/onboarding'
export const can = (action = 'view') => auth.can('onboarding', action)

export const links = [
  { href: '#/onboarding', label: 'Tracker', icon: 'user-check' },
  { href: '#/onboarding/induction', label: 'Induction', icon: 'presentation' },
]
export const heading = (title, desc, actions = '', active = '#/onboarding') =>
  html`${pageHeader(title, desc, actions)}${subnav(links, active, 'Onboarding')}`

export const STEP_ICONS = { documents: 'file-text', verification: 'badge-check', employee_record: 'id-card', it: 'laptop',
  project: 'briefcase', induction: 'presentation', complete: 'circle-check' }

const STATUS = { in_progress: ['In progress', 'info'], completed: ['Completed', 'success'], cancelled: ['Cancelled', 'secondary'] }
export const joinerStatusBadge = (s) => badge(...(STATUS[s] || [s, 'outline']), { dot: true })

const DOC_STATUS = { pending: ['To review', 'warning'], verified: ['Verified', 'success'], rejected: ['Rejected', 'danger'],
  missing: ['Missing', 'outline'], uploaded: ['To review', 'warning'] }
export const docStatusBadge = (s) => badge(...(DOC_STATUS[s] || [s, 'outline']), { dot: true })

const SUGGESTION = { match: ['Details match', 'success', 'circle-check'], mismatch: ['Mismatch found', 'danger', 'triangle-alert'],
  review: ['Check by eye', 'warning', 'eye'] }
export const suggestionBadge = (s) => { const [t, v, i] = SUGGESTION[s] || [s, 'outline']; return badge(t, v, { icon: i }) }

export const DOC_TYPES = [
  { value: 'aadhaar', label: 'Aadhaar card' }, { value: 'pan', label: 'PAN card' },
  { value: 'education_certificate', label: 'Education certificate' }, { value: 'experience_letter', label: 'Experience / relieving letter' },
  { value: 'address_proof', label: 'Address proof' }, { value: 'photo', label: 'Photograph' }, { value: 'other', label: 'Other document' },
]
export const TASK_STATUSES = [
  { value: 'pending', label: 'Pending' }, { value: 'in_progress', label: 'In progress' },
  { value: 'done', label: 'Done' }, { value: 'not_applicable', label: 'Not applicable' },
]
export const CHECK_ICONS = { pass: 'circle-check', warn: 'triangle-alert', fail: 'circle-x', manual: 'eye' }

export const numOrNull = (v) => (v === '' || v == null ? null : Number(v))

const cache = new Map()
function cached(key, loader, ttl = 30000) {
  const hit = cache.get(key)
  if (hit && Date.now() - hit.at < ttl) return hit.promise
  const promise = loader().catch((err) => { cache.delete(key); throw err })
  cache.set(key, { at: Date.now(), promise })
  return promise
}
auth.onChange(() => cache.clear())
export const lookups = () => cached('lookups', () => api.get('/lookups'))
/** The reporting manager picker: options for field(), bind() for the search (see people.js). */
export const managerChoice = (empty, current = null) => choosePerson({ keep: [{ value: '', label: empty }], current }).catch(() => ({ options: [{ value: '', label: empty }], bind: () => {} }))
export const onboardingUsers = () => cached('users', () => api.get(`${O}/users`))
