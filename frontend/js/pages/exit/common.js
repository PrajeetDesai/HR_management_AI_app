/** Shared helpers for exit management screens (Compliance & Exit). */
import { api } from '../../api.js'
import { auth } from '../../auth.js'
import { html } from '../../dom.js'
import { badge, pageHeader, subnav } from '../../ui.js'
import { complianceLinks } from '../payroll/common.js'

export const X = '/exit'
export const can = (action = 'view') => auth.can('compliance_exit', action)
export const isHR = () => ['admin', 'hr'].includes(auth.user.role) && can('update')
export const readsInterviews = () => ['admin', 'hr'].includes(auth.user.role)

export const heading = (title, desc, actions = '', active = '#/compliance-exit/exits') =>
  html`${pageHeader(title, desc, actions)}${complianceLinks().length > 1 ? subnav(complianceLinks(), active, 'Compliance and exit') : ''}`

const ST = { pending: ['Awaiting approval', 'warning'], notice: ['Serving notice', 'info'], completed: ['Completed', 'success'],
  rejected: ['Not accepted', 'danger'], withdrawn: ['Withdrawn', 'secondary'] }
export const exitStatus = (s) => badge(...(ST[s] || [s, 'outline']), { dot: true })
const CL = { pending: ['Pending', 'warning'], in_progress: ['In progress', 'info'], cleared: ['Cleared', 'success'] }
export const clearanceStatus = (s) => badge(...(CL[s] || [s, 'outline']), { dot: true })
const FS = { draft: ['Draft', 'secondary'], pending: ['In approval', 'warning'], approved: ['Approved', 'success'] }
export const fnfStatus = (s) => badge(...(FS[s] || [s, 'outline']), { dot: true })
const KT = { pending: ['Pending', 'warning'], in_progress: ['In progress', 'info'], done: ['Done', 'success'] }
export const ktStatus = (s) => badge(...(KT[s] || [s, 'outline']), { dot: true })
export const DEPT = { it: ['IT', 'laptop'], finance: ['Finance', 'wallet'], admin: ['Admin', 'building-2'], manager: ['Manager', 'user-check'] }

let metaCache
export const meta = () => (metaCache ||= api.get(`${X}/meta`).catch((err) => { metaCache = null; throw err }))
