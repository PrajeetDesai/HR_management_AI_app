/**
 * App shell: sidebar (collapsible on desktop, off-canvas on mobile), topbar
 * with quick search (Ctrl+K), theme switcher, notification bell and user menu, and badge counts.
 * A highlight slides to the active menu item.
 */
import { api } from './api.js'
import { auth } from './auth.js'
import { theme } from './theme.js'
import { $, $$, debounce, html, on, raw, render } from './dom.js'
import { timeAgo, titleCase } from './format.js'
import { avatar, dropdown, ico, skeleton } from './ui.js'
import { icon } from './icons.js'

export const NAV = [
  { title: 'Overview', items: [
    { to: '/', label: 'Dashboard', icon: 'layout-dashboard' },
    { to: '/employees', label: 'Employees', icon: 'users', module: 'employees' },
    { to: '/approvals', label: 'Approvals', icon: 'square-check', module: 'approvals', badge: 'approvals' },
    { to: '/notifications', label: 'Notifications', icon: 'bell', badge: 'notifications' },
  ] },
  { title: 'Modules', items: [
    { to: '/recruitment', label: 'Recruitment', icon: 'briefcase-business', module: 'recruitment' },
    { to: '/onboarding', label: 'Onboarding', icon: 'user-plus', module: 'onboarding' },
    { to: '/attendance-payroll', label: 'Attendance & Payroll', icon: 'calendar-clock', module: 'attendance_payroll' },
    { to: '/workforce-planning', label: 'Workforce Planning', icon: 'activity', module: 'workforce_planning' },
    { to: '/employee-relations', label: 'Employee Relations', icon: 'heart-handshake', module: 'employee_relations' },
    { to: '/strategic', label: 'Strategic', icon: 'flag', when: () => auth.can('workforce_planning') || auth.can('employee_relations', 'update') },
    { to: '/compliance-exit', label: 'Compliance & Exit', icon: 'clipboard-check', module: 'compliance_exit', action: 'export' },
    { to: '/compliance-exit/exits', label: 'Exit', icon: 'door-open', module: 'compliance_exit', when: () => !auth.can('compliance_exit', 'export') },
    { to: '/analytics', label: 'Analytics', icon: 'chart-column', module: 'analytics' },
  ] },
  { title: 'Administration', items: [
    { to: '/settings', label: 'Settings', icon: 'settings' },
    { to: '/privacy', label: 'Privacy (DPDP)', icon: 'shield-check', module: 'privacy', action: 'approve' },
    { to: '/design-system', label: 'Design System', icon: 'palette', roles: ['admin'] },
  ] },
]

const counts = { notifications: 0, approvals: 0 }
let pollTimer = null

const visible = (item) => (!item.module || auth.can(item.module, item.action)) && (!item.roles || auth.hasRole(...item.roles)) && (!item.when || item.when())

function navHTML() {
  return NAV.map((section) => {
    const items = section.items.filter(visible)
    if (!items.length) return ''
    return html`<div class="nav-section"><p class="nav-heading">${section.title}</p><ul>${items.map((it) =>
      html`<li><a class="nav-link" href="#${it.to}" data-nav="${it.to}" title="${it.label}">${ico(it.icon)}<span class="nav-text">${it.label}</span>
        ${it.badge ? html`<span class="nav-badge hidden" data-badge="${it.badge}"></span>` : ''}</a></li>`)}</ul></div>`
  })
}

const themeIcon = () => (theme.value === 'dark' ? 'moon' : theme.value === 'light' ? 'sun' : 'monitor')

export function renderShell(root) {
  const u = auth.user
  document.body.classList.toggle('sidebar-collapsed', localStorage.getItem('hrms-sidebar') === 'collapsed')
  render(root, html`
    <a class="skip-link" href="#main" data-skip>Skip to content</a>
    <aside class="sidebar" id="sidebar" aria-label="Sidebar">
      <div class="brand"><div class="brand-mark">HR</div><div class="brand-text"><p class="brand-name">HR Management System</p><p class="brand-sub">People Operations</p></div></div>
      <nav class="nav" aria-label="Main"><span class="nav-indicator" aria-hidden="true"></span>${navHTML()}</nav>
      <div class="sidebar-foot"><button type="button" class="collapse-btn" data-collapse aria-expanded="true" aria-label="Collapse sidebar">${ico('chevrons-left')}<span class="collapse-label">Collapse</span></button></div>
    </aside>
    <div class="shell">
      <header class="topbar">
        <button type="button" class="btn btn-ghost btn-icon menu-toggle" data-open-menu aria-label="Open menu" aria-controls="sidebar" aria-expanded="false">${ico('menu', 'icon-lg')}</button>
        <button type="button" class="topbar-search" data-open-palette aria-keyshortcuts="Control+K">${ico('search')}<span class="topbar-search-text">Search pages, people, actions</span><kbd aria-hidden="true">Ctrl K</kbd></button>
        <div class="topbar-spacer"></div>
        <div class="dropdown" data-theme-menu>
          <button type="button" class="btn btn-ghost btn-icon" data-menu-trigger aria-label="Theme: ${theme.value}. Change theme">${ico(themeIcon(), 'icon-lg')}</button>
          <div class="menu hidden" role="menu" aria-label="Theme">
            ${['light', 'dark', 'system'].map((t) => html`<button type="button" class="menu-item ${theme.value === t ? 'active' : ''}" role="menuitem" data-set-theme="${t}">${ico({ light: 'sun', dark: 'moon', system: 'monitor' }[t])}${titleCase(t)}</button>`)}
          </div>
        </div>
        <div class="dropdown" data-notif-menu>
          <button type="button" class="btn btn-ghost btn-icon bell" data-menu-trigger aria-label="Notifications, 0 unread">${ico('bell', 'icon-lg')}<span class="bell-count hidden" aria-hidden="true"></span></button>
          <div class="menu popover hidden" role="menu" aria-label="Notifications">
            <div class="flex justify-between items-center card-pad"><p class="bold">Notifications</p>
              <button type="button" class="btn btn-ghost btn-sm" data-mark-all role="menuitem">${ico('check-check')}Mark all read</button></div>
            <ul class="list-divided" data-notif-list></ul>
            <a class="menu-item justify-between bold" href="#/notifications" role="menuitem">View all ${ico('arrow-right')}</a>
          </div>
        </div>
        <span class="topbar-divider" aria-hidden="true"></span>
        <div class="dropdown" data-user-menu>
          <button type="button" class="user-btn" data-menu-trigger>${avatar(u.full_name, 'sm', u.photo_url)}
            <span class="user-meta"><span class="user-name truncate block">${u.full_name}</span><span class="user-role">${titleCase(u.role)}</span></span><span class="sr-only">Account menu</span></button>
          <div class="menu hidden" role="menu" aria-label="Account">
            <p class="menu-label truncate">${u.email}</p><div class="menu-sep"></div>
            <a class="menu-item" role="menuitem" href="${u.employee_id ? `#/employees/${u.employee_id}` : '#/settings'}">${ico('user')}My profile</a>
            <a class="menu-item" role="menuitem" href="#/settings">${ico('settings')}Settings</a>
            <div class="menu-sep"></div>
            <button type="button" class="menu-item danger" role="menuitem" data-logout>${ico('log-out')}Sign out</button>
          </div>
        </div>
      </header>
      <main id="main" tabindex="-1"></main>
    </div>`)

  const body = document.body
  const sidebar = $('#sidebar', root)
  const menuBtn = $('[data-open-menu]', root)
  const closeMobile = () => {
    body.classList.remove('sidebar-open')
    $('.sidebar-scrim')?.remove()
    menuBtn.setAttribute('aria-expanded', 'false')
  }
  menuBtn.addEventListener('click', () => {
    body.classList.add('sidebar-open')
    menuBtn.setAttribute('aria-expanded', 'true')
    const scrim = document.createElement('div')
    scrim.className = 'sidebar-scrim'
    scrim.addEventListener('click', closeMobile)
    document.body.appendChild(scrim)
    $('.nav-link', sidebar)?.focus()
  })
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && body.classList.contains('sidebar-open')) { closeMobile(); menuBtn.focus() } })
  on(sidebar, 'click', '.nav-link', closeMobile)
  $('[data-skip]', root).addEventListener('click', (e) => { e.preventDefault(); $('#main').focus() })

  $('[data-collapse]', root).addEventListener('click', (e) => {
    $('.nav-indicator', sidebar)?.classList.remove('on') // fades out while the sidebar changes width
    const collapsed = body.classList.toggle('sidebar-collapsed')
    localStorage.setItem('hrms-sidebar', collapsed ? 'collapsed' : 'expanded')
    e.currentTarget.setAttribute('aria-expanded', String(!collapsed))
    e.currentTarget.setAttribute('aria-label', collapsed ? 'Expand sidebar' : 'Collapse sidebar')
  })

  sidebar.addEventListener('transitionend', (e) => { if (e.target === sidebar && e.propertyName === 'width') placeIndicator(false) })
  window.addEventListener('resize', relayout)

  // Theme menu
  const themeWrap = $('[data-theme-menu]', root)
  dropdown(themeWrap)
  on(themeWrap, 'click', '[data-set-theme]', (e, b) => {
    theme.set(b.dataset.setTheme)
    $$('[data-set-theme]', themeWrap).forEach((x) => x.classList.toggle('active', x === b))
    const trig = $('[data-menu-trigger]', themeWrap)
    trig.innerHTML = icon(themeIcon(), 'icon-lg')
    trig.setAttribute('aria-label', `Theme: ${theme.value}. Change theme`)
  })

  // Notifications popover
  const notifWrap = $('[data-notif-menu]', root)
  dropdown(notifWrap, { onOpen: loadNotifications })
  on(notifWrap, 'click', '[data-mark-all]', async () => { await api.post('/notifications/mark-read', {}); refreshCounts() })
  on(notifWrap, 'click', '[data-notif]', async (e, b) => {
    if (b.dataset.unread === 'true') api.post('/notifications/mark-read', { ids: [Number(b.dataset.notif)] }).then(refreshCounts)
    if (b.dataset.link) window.location.hash = `#${b.dataset.link}`
  })

  // User menu
  const userWrap = $('[data-user-menu]', root)
  dropdown(userWrap)
  $('[data-logout]', userWrap).addEventListener('click', async () => { await auth.logout(); window.location.hash = '#/login' })

  refreshCounts()
  clearInterval(pollTimer)
  pollTimer = setInterval(() => document.visibilityState === 'visible' && refreshCounts(), 30000)
}

async function loadNotifications() {
  const list = $('[data-notif-list]')
  render(list, html`<li class="card-pad stack-sm">${skeleton('sk-line')}${skeleton('sk-line sk-w-75')}</li>`)
  try {
    const { items } = await api.get('/notifications', { page_size: 6 })
    render(list, items.length ? items.map((n) => html`<li><button type="button" role="menuitem" class="notif-item ${n.is_read ? '' : 'unread'}"
        data-notif="${n.id}" data-unread="${!n.is_read}" data-link="${n.link || ''}">
        <span class="${n.is_read ? '' : 'unread-dot'} mt-2" aria-hidden="true"></span>
        <span class="min-w-0"><span class="notif-title block truncate">${n.title}</span>
          ${n.body ? html`<span class="block muted text-xs">${n.body}</span>` : ''}
          <span class="block muted text-xs">${timeAgo(n.created_at)}</span></span>${n.is_read ? '' : raw('<span class="sr-only">(unread)</span>')}</button></li>`)
      : html`<li class="card-pad muted">You're all caught up.</li>`)
  } catch {
    render(list, html`<li class="card-pad muted">Couldn't load notifications.</li>`)
  }
}

export async function refreshCounts() {
  if (!auth.user) return
  const [n, a] = await Promise.allSettled([
    api.get('/notifications/unread-count'),
    auth.can('approvals') ? api.get('/approvals/inbox/count') : Promise.resolve({ count: 0 }),
  ])
  counts.notifications = n.status === 'fulfilled' ? n.value.count : 0
  counts.approvals = a.status === 'fulfilled' ? a.value.count : 0
  for (const el of $$('[data-badge]')) {
    const c = counts[el.dataset.badge]
    el.textContent = c > 99 ? '99+' : c
    el.classList.toggle('hidden', !c)
  }
  const bell = $('[data-notif-menu] [data-menu-trigger]')
  if (bell) {
    const shown = counts.notifications > 99 ? '99+' : counts.notifications
    bell.setAttribute('aria-label', `Notifications, ${shown} unread`)
    const badge = $('.bell-count', bell)
    badge.textContent = shown
    badge.classList.toggle('hidden', !counts.notifications)
  }
  document.dispatchEvent(new CustomEvent('countschange', { detail: { ...counts } }))
}
export const getCounts = () => ({ ...counts })

/** Highlight the active sidebar link. */
export function setActiveNav(path) {
  for (const a of $$('[data-nav]')) {
    const to = a.dataset.nav
    const active = to === '/' ? path === '/' : path === to || path.startsWith(`${to}/`)
    if (active) a.setAttribute('aria-current', 'page')
    else a.removeAttribute('aria-current')
  }
  placeIndicator()
}

/** Move the highlight behind the active menu item (instantly the first time and after a resize). */
function placeIndicator(animate = true) {
  const nav = $('#sidebar .nav')
  const mark = nav && $('.nav-indicator', nav)
  if (!mark) return
  const a = $('.nav-link[aria-current="page"]', nav)
  nav.classList.toggle('has-indicator', Boolean(a))
  if (!a) { mark.classList.remove('on'); return }
  mark.classList.toggle('instant', !animate || !mark.classList.contains('on'))
  mark.style.width = `${a.offsetWidth}px`
  mark.style.height = `${a.offsetHeight}px`
  mark.style.transform = `translate(${a.offsetLeft}px, ${a.offsetTop}px)`
  mark.classList.add('on')
}
const relayout = debounce(() => placeIndicator(false), 120)

/** What the quick search (Ctrl+K) offers: the pages in this user's menu and a few actions. */
export function paletteOptions() {
  const dark = theme.value === 'dark'
  return {
    pages: NAV.flatMap((s) => s.items.filter(visible).map((it) => ({ label: it.label, to: it.to, icon: it.icon, group: s.title }))),
    actions: [
      { label: dark ? 'Switch to light theme' : 'Switch to dark theme', icon: dark ? 'sun' : 'moon', hint: 'Appearance',
        run: () => $(`[data-theme-menu] [data-set-theme="${dark ? 'light' : 'dark'}"]`)?.click() },
      { label: 'My profile', icon: 'user', hint: 'Account', run: () => { window.location.hash = auth.user?.employee_id ? `#/employees/${auth.user.employee_id}` : '#/settings' } },
      { label: 'Mark all notifications read', icon: 'check-check', hint: 'Notifications', run: async () => { await api.post('/notifications/mark-read', {}); refreshCounts() } },
      { label: 'Sign out', icon: 'log-out', hint: 'Account', run: () => $('[data-logout]')?.click() },
    ],
  }
}

export function stopShell() { clearInterval(pollTimer) }
