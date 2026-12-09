/** Shared helpers for Workforce Planning screens. */
import { api } from '../../api.js'
import { auth } from '../../auth.js'
import { html } from '../../dom.js'
import { pageHeader, subnav } from '../../ui.js'

export const W = '/workforce'
export const can = (action = 'view') => auth.can('workforce_planning', action)
export const links = [
  { href: '#/workforce-planning', label: 'Headcount & sites', icon: 'users' },
  { href: '#/workforce-planning/skills', label: 'Skills & gaps', icon: 'grid-3x3' },
  { href: '#/workforce-planning/movements', label: 'Movements & bench', icon: 'arrow-left-right' },
  { href: '#/workforce-planning/training', label: 'Training', icon: 'graduation-cap' },
]
export const heading = (title, desc, actions = '', active = '#/workforce-planning') =>
  html`${pageHeader(title, desc, actions)}${subnav(links, active, 'Workforce planning')}`
export const LEVELS = ['None', 'Beginner', 'Basic', 'Proficient', 'Advanced', 'Expert']
export const isoToday = () => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}` }

let lk = null
export const lookups = () => (lk ||= api.get('/lookups').catch((e) => { lk = null; throw e }))
auth.onChange(() => { lk = null })
