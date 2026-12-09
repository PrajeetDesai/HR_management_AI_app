/** Shared helpers for Employee Relations screens. */
import { auth } from '../../auth.js'
import { html } from '../../dom.js'
import { badge, pageHeader, subnav } from '../../ui.js'

export const R = '/relations'
export const can = (action = 'view') => auth.can('employee_relations', action)
export const isHR = () => can('update')
/** Managers (anyone with people below them) and HR - the server checks the reporting line. */
export const isStaff = () => isHR() || auth.user.role === 'manager'

export const links = () => [
  { href: '#/employee-relations', label: 'Surveys', icon: 'smile' },
  { href: '#/employee-relations/grievances', label: 'Grievances', icon: 'megaphone' },
  { href: '#/employee-relations/appraisals', label: 'Appraisals', icon: 'target' },
  { href: '#/employee-relations/engagement', label: 'Feedback & events', icon: 'party-popper' },
  isStaff() && { href: '#/employee-relations/cases', label: 'Cases', icon: 'gavel' },
].filter(Boolean)
export const heading = (title, desc, actions = '', active = '#/employee-relations') =>
  html`${pageHeader(title, desc, actions)}${subnav(links(), active, 'Employee relations')}`

const ST = { open: ['Open', 'warning'], in_progress: ['In progress', 'info'], resolved: ['Resolved', 'success'], closed: ['Closed', 'secondary'],
  draft: ['Draft', 'outline'], active: ['Active', 'info'], completed: ['Completed', 'success'], self_review: ['Self review', 'warning'],
  manager_review: ['Manager review', 'info'], pending: ['Pending', 'warning'], approved: ['Approved', 'success'], rejected: ['Rejected', 'danger'],
  cancelled: ['Cancelled', 'secondary'], planned: ['Planned', 'info'], done: ['Done', 'success'], on_hold: ['On hold', 'secondary'] }
export const status = (s) => badge(...(ST[s] || [s, 'outline']), { dot: true })
const PRI = { high: ['High', 'danger'], medium: ['Medium', 'warning'], low: ['Low', 'secondary'] }
export const priority = (p) => badge(...(PRI[p] || [p, 'outline']))
export const label = (s = '') => s.replace(/_/g, ' ').replace(/^\w/, (c) => c.toUpperCase())
export const CATEGORIES = ['harassment', 'discrimination', 'compensation', 'workload', 'manager_conflict', 'safety', 'facilities', 'policy', 'other']
