/** Shared helpers for Attendance & Payroll and Compliance screens. */
import { auth } from '../../auth.js'
import { html } from '../../dom.js'
import { formatCurrency } from '../../format.js'
import { badge, pageHeader, subnav } from '../../ui.js'

export const can = (action = 'view') => auth.can('attendance_payroll', action)
export const canCompliance = (action = 'view') => auth.can('compliance_exit', action)
export const isHR = () => can('update')

export function links() {
  return [
    { href: '#/attendance-payroll', label: 'Attendance', icon: 'fingerprint' },
    { href: '#/attendance-payroll/leave', label: 'Leave', icon: 'calendar-range' },
    { href: '#/attendance-payroll/claims', label: 'Claims', icon: 'receipt' },
    { href: '#/attendance-payroll/payslips', label: 'Payslips', icon: 'wallet' },
    isHR() && { href: '#/attendance-payroll/payroll', label: 'Payroll runs', icon: 'calculator' },
    isHR() && { href: '#/attendance-payroll/roster', label: 'Roster', icon: 'calendar-clock' },
    isHR() && { href: '#/attendance-payroll/biometric', label: 'Biometric', icon: 'file-spreadsheet' },
  ].filter(Boolean)
}
export const heading = (title, desc, actions = '', active = '#/attendance-payroll') =>
  html`${pageHeader(title, desc, actions)}${subnav(links(), active, 'Attendance and payroll')}`

export const complianceLinks = () => [
  canCompliance('export') && { href: '#/compliance-exit', label: 'Compliance files', icon: 'landmark' },
  canCompliance('export') && { href: '#/compliance-exit/statutory', label: 'Statutory settings', icon: 'calculator' },
  { href: '#/compliance-exit/exits', label: 'Exits', icon: 'door-open' },
  canCompliance('export') && { href: '#/compliance-exit/contractors', label: 'Contractors', icon: 'hard-hat' },
  canCompliance('export') && { href: '#/compliance-exit/labour-laws', label: 'Labour law', icon: 'scroll-text' },
].filter(Boolean)
export const complianceHeading = (title, desc, actions = '', active = '#/compliance-exit') =>
  html`${pageHeader(title, desc, actions)}${subnav(complianceLinks(), active, 'Compliance')}`

export const inr = (v) => formatCurrency(v)
export const monthLabel = (y, m) => new Date(y, m - 1, 1).toLocaleDateString('en-IN', { month: 'long', year: 'numeric' })
export const ymNow = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}` }
export const isoDate = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
export const hm = (t) => (t ? String(t).slice(0, 5) : '—')
export const hours = (min) => (min ? `${Math.floor(min / 60)}h ${String(min % 60).padStart(2, '0')}m` : '—')

const STATUS = { present: ['Present', 'success'], half_day: ['Half day', 'warning'], absent: ['Absent', 'danger'], leave: ['Leave', 'info'],
  holiday: ['Holiday', 'secondary'], weekly_off: ['Weekly off', 'secondary'], pending: ['Pending', 'warning'], approved: ['Approved', 'success'],
  rejected: ['Rejected', 'danger'], cancelled: ['Cancelled', 'secondary'], paid: ['Paid', 'success'], draft: ['Draft', 'outline'],
  reviewed: ['Reviewed', 'info'], locked: ['Locked', 'success'] }
export const statusChip = (s) => badge(...(STATUS[s] || [s, 'outline']), { dot: true })
const FLAGS = { late: ['Late', 'warning'], missing_punch: ['Missing punch', 'danger'], early_exit: ['Early exit', 'warning'], absent: ['Absent', 'danger'] }
export const flagChips = (flags = []) => html`${flags.filter((f) => f !== 'absent').map((f) => badge(...(FLAGS[f] || [f, 'outline'])))}`
export const DAY_TONES = { present: 'success', half_day: 'warning', absent: 'danger', leave: 'info', holiday: 'primary', weekly_off: 'muted' }
export const DAY_LABELS = { present: 'Present', half_day: 'Half day', absent: 'Absent', leave: 'Leave', holiday: 'Holiday', weekly_off: 'Off' }
