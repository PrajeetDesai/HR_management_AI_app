/**
 * Reusable UI components (plain JavaScript).
 *
 * Markup helpers return html`` (escaped) strings; interactive components take
 * a container element and wire up their own events. All are keyboard
 * accessible and respect prefers-reduced-motion.
 */
import { $, $$, create, debounce, esc, html, on, prefersReducedMotion, raw, render, uid } from './dom.js'
import { icon } from './icons.js'
import { portrait } from './portrait.js'
import { formatNumber, formatValue, titleCase } from './format.js'

// ===========================================================================
// Small markup helpers
// ===========================================================================
export const ico = (name, cls) => raw(icon(name, cls))

/** btn('Save', { variant: 'primary', icon: 'check', size: 'sm', attrs: 'data-action="save"' }) */
export function btn(label, { variant = 'primary', icon: ic, size, attrs = '', type = 'button', iconOnly = false, block = false } = {}) {
  const cls = ['btn', `btn-${variant}`, size && `btn-${size}`, iconOnly && 'btn-icon', block && 'btn-block'].filter(Boolean).join(' ')
  const aria = iconOnly ? html` aria-label="${label}"` : ''
  return html`<button type="${type}" class="${cls}"${aria} ${raw(attrs)}>${ic ? ico(ic) : ''}${iconOnly ? '' : html`<span>${label}</span>`}</button>`
}

/** Show a spinner and disable a button while a promise runs. A disabled button loses the keyboard focus, so it is given back. */
let busyFocus = null
export async function withBusy(button, fn) {
  if (!button) return fn()
  const original = button.innerHTML
  const hadFocus = document.activeElement === button
  if (hadFocus) busyFocus = button
  button.disabled = true
  button.setAttribute('aria-busy', 'true')
  button.innerHTML = icon('loader-circle', 'spinner') + `<span>${esc(button.textContent.trim())}</span>`
  try { return await fn() } finally {
    button.disabled = false
    button.removeAttribute('aria-busy')
    button.innerHTML = original
    if (busyFocus === button) busyFocus = null
    if (hadFocus && button.isConnected && document.activeElement === document.body) button.focus({ preventScroll: true })
  }
}

export const badge = (text, variant = 'default', { dot = false, icon: ic } = {}) =>
  html`<span class="badge badge-${variant}">${dot ? raw('<span class="dot" aria-hidden="true"></span>') : ''}${ic ? ico(ic) : ''}${text}</span>`

const STATUS = {
  active: 'success', approved: 'success', completed: 'success',
  notice: 'warning', pending: 'warning', waiting: 'secondary',
  exited: 'secondary', cancelled: 'secondary', skipped: 'secondary', inactive: 'secondary',
  rejected: 'danger', locked: 'danger',
}
export const statusBadge = (status) => badge(titleCase(status || 'unknown'), STATUS[status] || 'outline', { dot: true })

/** A person's picture: their uploaded photo (a signed link from the API) over a drawn portrait made from the name. */
export const avatar = (name = '', size = '', photo = null) =>
  html`<span class="avatar avatar-photo ${size ? `avatar-${size}` : ''}" aria-hidden="true">${raw(portrait(name))}${photo
    ? html`<img src="${photo}" alt="" loading="lazy" decoding="async">` : ''}</span>`

// A photo that can't be shown (e.g. its link has expired) is removed, which uncovers the drawn portrait under it.
document.addEventListener('error', (e) => {
  if (e.target instanceof HTMLImageElement && e.target.parentElement?.classList.contains('avatar-photo')) e.target.remove()
}, true)

const ALERT_ICONS = { info: 'info', success: 'circle-check', warning: 'triangle-alert', error: 'circle-alert' }
export const alertBox = (variant, title, body = '') =>
  html`<div class="alert alert-${variant}" role="${variant === 'error' ? 'alert' : 'status'}">${ico(ALERT_ICONS[variant])}
    <div>${title ? html`<p class="alert-title">${title}</p>` : ''}${body ? html`<div class="alert-body">${body}</div>` : ''}</div></div>`

export const skeleton = (cls = 'sk-line') => html`<div class="skeleton ${cls}" aria-hidden="true"></div>`
export const loading = (inner, label = 'Loading…') =>
  html`<div role="status" aria-live="polite"><span class="sr-only">${label}</span>${inner}</div>`
export const skeletonRows = (n = 3, cls = 'sk-row') => loading(html`<div class="stack-sm">${Array.from({ length: n }, () => skeleton(cls))}</div>`)

export function emptyState({ icon: ic = 'inbox', title, description, action = '', compact = false }) {
  return html`<div class="empty ${compact ? 'compact' : ''}">
    <div class="empty-art"><div class="empty-icon">${ico(ic)}</div></div>
    <h3 class="empty-title">${title}</h3>
    ${description ? html`<p class="empty-desc">${description}</p>` : ''}
    ${action ? html`<div class="empty-action">${action}</div>` : ''}
  </div>`
}

export const pageHeader = (title, description = '', actions = '') =>
  html`<div class="page-header"><div class="min-w-0"><h1 class="page-title">${title}</h1>
    ${description ? html`<p class="page-desc">${description}</p>` : ''}</div>
    ${actions ? html`<div class="page-actions">${actions}</div>` : ''}</div>`

// ===========================================================================
// Form fields
// ===========================================================================
/**
 * field({ label: 'Email', name: 'email', type: 'email', required: true, hint, value, options })
 * type: text|email|password|tel|number|date|select|textarea
 */
export function field({ label, name, type = 'text', value = '', required = false, hint = '', placeholder = '',
  options = [], attrs = '', icon: ic, autocomplete = '' }) {
  const id = uid(`f-${name}`)
  const hintId = `${id}-hint`
  const describedBy = [hint && hintId, `${id}-error`].filter(Boolean).join(' ')
  const common = html`id="${id}" name="${name}" aria-describedby="${describedBy}" ${required ? raw('aria-required="true"') : ''} ${autocomplete ? html`autocomplete="${autocomplete}"` : ''} ${raw(attrs)}`
  let control
  if (type === 'select') {
    control = html`<select class="select" ${common}>${options.map((o) =>
      html`<option value="${o.value}" ${String(o.value) === String(value ?? '') ? raw('selected') : ''}>${o.label}</option>`)}</select>`
  } else if (type === 'textarea') {
    control = html`<textarea class="textarea" ${common} placeholder="${placeholder}">${value ?? ''}</textarea>`
  } else if (type === 'password') {
    control = html`<div class="input-group has-action no-icon"><input class="input" type="password" ${common} value="${value ?? ''}" placeholder="${placeholder}">
      <button type="button" class="input-action" data-toggle-password aria-label="Show password" aria-pressed="false">${ico('eye')}</button></div>`
  } else {
    const input = html`<input class="input" type="${type}" ${common} value="${value ?? ''}" placeholder="${placeholder}">`
    control = ic ? html`<div class="input-group">${ico(ic)}${input}</div>` : input
  }
  return html`<div class="field" data-field="${name}">
    ${label ? html`<div class="field-label"><label for="${id}">${label}</label>${required ? raw('<span class="field-required" aria-hidden="true">*</span>') : ''}</div>` : ''}
    ${control}
    ${hint ? html`<p class="field-hint" id="${hintId}">${hint}</p>` : ''}
    <p class="field-error hidden" id="${id}-error" role="alert"></p>
  </div>`
}

/** Wire show/hide password buttons inside a root element. */
export function bindPasswordToggles(root) {
  on(root, 'click', '[data-toggle-password]', (e, b) => {
    const input = b.parentElement.querySelector('input')
    const show = input.type === 'password'
    input.type = show ? 'text' : 'password'
    b.setAttribute('aria-pressed', String(show))
    b.setAttribute('aria-label', show ? 'Hide password' : 'Show password')
    b.innerHTML = icon(show ? 'eye-off' : 'eye')
  })
}

const named = (wrap, name) => $$('input, select, textarea', wrap).find((c) => c.name === name) || $('input, select, textarea', wrap)
/** Show { fieldName: message } errors under matching fields (and clear others). */
export function setFieldErrors(form, errors = {}) {
  for (const wrap of $$('[data-field]', form)) {
    const name = wrap.dataset.field
    const msg = errors[name]
    const control = named(wrap, name)
    const err = $('.field-error', wrap)
    if (!err) continue
    if (msg) {
      control?.setAttribute('aria-invalid', 'true')
      err.innerHTML = icon('circle-alert') + esc(msg)
      err.classList.remove('hidden')
    } else {
      control?.removeAttribute('aria-invalid')
      err.classList.add('hidden')
      err.textContent = ''
    }
  }
  const first = Object.keys(errors).find((k) => $(`[data-field="${k}"]`, form))
  if (first) named($(`[data-field="${first}"]`, form), first)?.focus()
}

export const PASSWORD_CHECKS = [
  ['At least 10 characters', (p) => p.length >= 10],
  ['An uppercase letter', (p) => /[A-Z]/.test(p)],
  ['A lowercase letter', (p) => /[a-z]/.test(p)],
  ['A number', (p) => /\d/.test(p)],
  ['A special character', (p) => /[^A-Za-z0-9]/.test(p)],
]
export const passwordIsStrong = (p) => PASSWORD_CHECKS.every(([, t]) => t(p))
export const passwordRules = () =>
  html`<ul class="rules" data-password-rules aria-label="Password requirements">${PASSWORD_CHECKS.map(([label]) =>
    html`<li>${ico('circle-check')}<span>${label}</span><span class="sr-only"> (not met)</span></li>`)}</ul>`
/** Keep a password-rules list in sync with an input. */
export function bindPasswordRules(input, list) {
  const update = () => $$('li', list).forEach((li, i) => {
    const ok = PASSWORD_CHECKS[i][1](input.value)
    li.classList.toggle('met', ok)
    li.lastElementChild.textContent = ok ? ' (met)' : ' (not met)'
  })
  input.addEventListener('input', update)
  update()
}

// ===========================================================================
// Toasts
// ===========================================================================
const TOAST_ICONS = { success: 'circle-check', error: 'circle-alert', warning: 'triangle-alert', info: 'info' }
function pushToast(type, title, description = '') {
  const region = $('#toasts')
  const el = create(html`<div class="toast toast-${type}" role="${type === 'error' ? 'alert' : 'status'}">
    ${ico(TOAST_ICONS[type])}
    <div class="flex-1 min-w-0"><p class="toast-title">${title}</p>${description ? html`<p class="muted">${description}</p>` : ''}</div>
    <button type="button" class="btn btn-ghost btn-icon btn-sm" aria-label="Dismiss notification">${ico('x')}</button></div>`)
  const remove = () => { el.classList.add('leaving'); setTimeout(() => el.remove(), 160) }
  let timer = setTimeout(remove, type === 'error' ? 7000 : 4000)
  el.addEventListener('mouseenter', () => clearTimeout(timer))
  el.addEventListener('mouseleave', () => { timer = setTimeout(remove, 2000) })
  el.querySelector('button').addEventListener('click', remove)
  region.appendChild(el)
  while (region.children.length > 5) region.firstElementChild.remove()
}
export const toast = {
  success: (t, d) => pushToast('success', t, d),
  error: (t, d) => pushToast('error', t, d),
  warning: (t, d) => pushToast('warning', t, d),
  info: (t, d) => pushToast('info', t, d),
}

// ===========================================================================
// Modal & drawer (native <dialog>: focus trap, Esc, focus return)
// ===========================================================================
function openOverlay(kind, { title, description = '', body, footer = '', size = 'md', side = 'right', onClose }) {
  const returnFocus = document.activeElement === document.body && busyFocus ? busyFocus : document.activeElement
  const titleId = uid('dlg-title')
  const descId = uid('dlg-desc')
  const cls = kind === 'modal' ? `modal modal-${size}` : `drawer ${side === 'left' ? 'drawer-left' : ''}`
  const dlg = create(html`<dialog class="${cls}" aria-labelledby="${titleId}" aria-describedby="${descId}">
    <div class="${kind}-panel">
      <div class="overlay-header">
        <div><h2 class="overlay-title" id="${titleId}">${title}</h2>
          <p class="${description ? 'muted' : 'sr-only'}" id="${descId}">${description || title}</p></div>
        <button type="button" class="btn btn-ghost btn-icon btn-sm" data-close aria-label="Close">${ico('x')}</button>
      </div>
      <div class="overlay-body">${body}</div>
      ${footer ? html`<div class="overlay-footer">${footer}</div>` : ''}
    </div></dialog>`)
  document.body.appendChild(dlg)
  document.body.classList.add('has-overlay')
  dlg.showModal()

  let closed = false
  const close = () => {
    if (closed) return
    closed = true
    dlg.classList.add('closing')
    setTimeout(() => {
      dlg.close()
      dlg.remove()
      if (!$('dialog[open]')) document.body.classList.remove('has-overlay')
      if (returnFocus?.isConnected) returnFocus.focus()
      else $('#main')?.focus({ preventScroll: true }) // the list was drawn again: go on from the start of the page
      onClose?.()
    }, prefersReducedMotion() ? 0 : 160)
  }
  dlg.addEventListener('cancel', (e) => { e.preventDefault(); close() }) // Esc
  dlg.addEventListener('click', (e) => { if (e.target === dlg) close() }) // backdrop
  on(dlg, 'click', '[data-close]', close)
  return { el: dlg, body: $('.overlay-body', dlg), close }
}
export const openModal = (opts) => openOverlay('modal', opts)
export const openDrawer = (opts) => openOverlay('drawer', opts)

/** await confirmDialog({ title, description, confirmLabel, danger }) -> true/false */
export function confirmDialog({ title, description, confirmLabel = 'Confirm', danger = false }) {
  return new Promise((resolve) => {
    let result = false
    const m = openModal({
      title, size: 'sm', body: html`<p class="muted">${description}</p>`,
      footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn(confirmLabel, { variant: danger ? 'danger' : 'primary', attrs: 'data-confirm' })}`,
      onClose: () => resolve(result),
    })
    $('[data-confirm]', m.el).addEventListener('click', () => { result = true; m.close() })
  })
}

// ===========================================================================
// Tabs (WAI-ARIA tabs pattern: arrow keys, Home/End)
// ===========================================================================
/**
 * tabs(container, { tabs: [{ id, label, icon, count }], active, onChange(id, panelEl) })
 * onChange is called to (re)render the active panel.
 */
/** Scrolls a row that is wider than the screen (tabs, section links) until one of its items is in the middle. */
export function showInRow(item) {
  const row = item?.parentElement
  if (!row || row.scrollWidth <= row.clientWidth) return
  const [a, b] = [item.getBoundingClientRect(), row.getBoundingClientRect()]
  row.scrollLeft += a.left - b.left - (b.width - a.width) / 2
}

export function tabs(container, { tabs: items, active, onChange }) {
  const base = uid('tabs')
  render(container, html`<div class="tabs-list" role="tablist">${items.map((t) =>
    html`<button type="button" role="tab" class="tab" id="${base}-${t.id}" aria-controls="${base}-${t.id}-panel" data-tab="${t.id}" aria-selected="false" tabindex="-1">
      ${t.icon ? ico(t.icon) : ''}${t.label}${t.count ? html`<span class="tab-count">${t.count}</span>` : ''}</button>`)}</div>
    ${items.map((t) => html`<div class="tab-panel" role="tabpanel" id="${base}-${t.id}-panel" aria-labelledby="${base}-${t.id}" tabindex="0" hidden></div>`)}`)
  const select = (id, focus = false) => {
    for (const t of $$('[role=tab]', container)) {
      const on_ = t.dataset.tab === id
      t.setAttribute('aria-selected', String(on_))
      t.tabIndex = on_ ? 0 : -1
      if (on_ && focus) t.focus()
      if (on_) showInRow(t)
    }
    const old = $(`#${base}-${id}-panel`, container)
    const shown = !old.hidden
    for (const p of $$('[role=tabpanel]', container)) p.hidden = p.id !== `${base}-${id}-panel`
    // A fresh panel each time the tab draws itself (as <main> is for each page): the listeners it put on the panel last time
    // must not run twice. What the tab showed stays on screen until it draws itself again.
    const panel = old.cloneNode(false)
    panel.classList.toggle('no-fade', shown) // already on screen: no second fade-in
    panel.append(...old.childNodes)
    old.replaceWith(panel)
    if (onChange && !panel.childElementCount) render(panel, skeletonRows(4)) // until the tab draws itself
    onChange?.(id, panel)
  }
  on(container, 'click', '[role=tab]', (e, t) => select(t.dataset.tab))
  on(container, 'keydown', '[role=tab]', (e, t) => {
    const ids = items.map((i) => i.id)
    let i = ids.indexOf(t.dataset.tab)
    if (e.key === 'ArrowRight') i = (i + 1) % ids.length
    else if (e.key === 'ArrowLeft') i = (i - 1 + ids.length) % ids.length
    else if (e.key === 'Home') i = 0
    else if (e.key === 'End') i = ids.length - 1
    else return
    e.preventDefault()
    select(ids[i], true)
  })
  select(items.some((t) => t.id === active) ? active : items[0].id) // a link may name a tab this person does not have
  return { select }
}

// ===========================================================================
// Dropdown menu
// ===========================================================================
/**
 * dropdown(wrapperEl) - wrapper contains a [data-menu-trigger] button and a
 * .menu element (hidden). Handles open/close, outside click, Esc, arrow keys.
 */
export function dropdown(wrapper, { onOpen } = {}) {
  const trigger = $('[data-menu-trigger]', wrapper)
  const menu = $('.menu', wrapper)
  const items = () => $$('[role=menuitem]', menu)
  trigger.setAttribute('aria-haspopup', 'true')
  trigger.setAttribute('aria-expanded', 'false')
  const close = (refocus = false) => {
    if (menu.classList.contains('hidden')) return
    menu.classList.add('hidden')
    trigger.setAttribute('aria-expanded', 'false')
    document.removeEventListener('click', outside, true)
    if (refocus) trigger.focus()
  }
  const outside = (e) => { if (!wrapper.contains(e.target)) close() }
  const open = () => {
    menu.classList.remove('hidden')
    trigger.setAttribute('aria-expanded', 'true')
    document.addEventListener('click', outside, true)
    onOpen?.()
    items()[0]?.focus()
  }
  trigger.addEventListener('click', () => (menu.classList.contains('hidden') ? open() : close()))
  menu.addEventListener('keydown', (e) => {
    const list = items()
    const i = list.indexOf(document.activeElement)
    if (e.key === 'Escape') { e.preventDefault(); close(true) } else if (e.key === 'ArrowDown') { e.preventDefault(); list[(i + 1) % list.length]?.focus() } else if (e.key === 'ArrowUp') { e.preventDefault(); list[(i - 1 + list.length) % list.length]?.focus() } else if (e.key === 'Tab') close()
  })
  menu.addEventListener('click', (e) => { if (e.target.closest('[role=menuitem]')) close() })
  return { open, close }
}

// ===========================================================================
// Data table: sort, filter, pagination (client or server mode)
// ===========================================================================
/**
 * new DataTable(container, {
 *   columns: [{ key, header, sortable, render: (row) => html`` }],
 *   fetch: async ({ page, page_size, sort, order }) => ({ items, total }),  // server mode
 *   data: [...],                                                           // or client mode
 *   toolbar: html``, searchable, onRowClick, empty: { title, description, icon }, caption
 * })
 * In server mode `searchable: true` (or the placeholder text) adds a search box and passes what was typed as `search`.
 */
export class DataTable {
  constructor(el, opts) {
    this.el = el
    this.o = { pageSize: 10, searchable: !opts.fetch, ...opts }
    this.state = { page: 1, pageSize: this.o.pageSize, sort: opts.sort || null, query: '', rows: [], total: 0, loading: true, error: null }
    this.seq = 0 // a slow answer must not replace a newer one
    this.mount()
    this.load()
  }

  mount() {
    const { toolbar, searchable } = this.o
    render(this.el, html`<div class="card table-card">
      ${toolbar || searchable ? html`<div class="table-toolbar">
        ${searchable ? html`<div class="grow"><div class="input-group">${ico('search')}<input class="input" type="search" data-search placeholder="${typeof searchable === 'string' ? searchable : 'Search…'}" aria-label="Search table"></div></div>` : ''}
        ${toolbar || ''}</div>` : ''}
      <div data-body></div>
      <div class="table-footer">
        <p class="muted" aria-live="polite" data-summary></p>
        <div class="flex items-center gap-2">
          <label class="muted text-sm flex items-center gap-2">Rows <select class="select btn-sm" data-page-size aria-label="Rows per page">
            ${[...new Set([10, 20, 50, this.state.pageSize])].sort((a, b) => a - b).map((n) => html`<option value="${n}" ${n === this.state.pageSize ? raw('selected') : ''}>${n}</option>`)}</select></label>
          <nav class="pager" aria-label="Pagination">
            ${btn('First page', { variant: 'outline', size: 'sm', icon: 'chevrons-left', iconOnly: true, attrs: 'data-page="first"' })}
            ${btn('Previous page', { variant: 'outline', size: 'sm', icon: 'chevron-left', iconOnly: true, attrs: 'data-page="prev"' })}
            <span class="pager-label" data-pager></span>
            ${btn('Next page', { variant: 'outline', size: 'sm', icon: 'chevron-right', iconOnly: true, attrs: 'data-page="next"' })}
            ${btn('Last page', { variant: 'outline', size: 'sm', icon: 'chevrons-right', iconOnly: true, attrs: 'data-page="last"' })}
          </nav>
        </div>
      </div></div>`)
    const s = this.state
    on(this.el, 'click', '[data-sort]', (e, b) => {
      const key = b.dataset.sort
      s.sort = s.sort?.key === key ? { key, order: s.sort.order === 'asc' ? 'desc' : 'asc' } : { key, order: 'asc' }
      s.page = 1
      this.load()
    })
    on(this.el, 'click', '[data-page]', (e, b) => {
      const pages = this.pages()
      s.page = { first: 1, prev: s.page - 1, next: s.page + 1, last: pages }[b.dataset.page]
      s.page = Math.min(Math.max(1, s.page), pages)
      this.load()
    })
    $('[data-page-size]', this.el).addEventListener('change', (e) => { s.pageSize = Number(e.target.value); s.page = 1; this.load() })
    const search = $('[data-search]', this.el)
    search?.addEventListener('input', debounce(() => { s.query = search.value.trim(); this.load({ resetPage: true }) }, this.o.fetch ? 300 : 200))
    on(this.el, 'click', '[data-retry]', () => this.load())
    if (this.o.onRowClick) {
      on(this.el, 'click', 'tr[data-row]', (e, tr) => { if (!e.target.closest('a,button,input,select')) this.o.onRowClick(this.state.rows[tr.dataset.row]) })
      on(this.el, 'keydown', 'tr[data-row]', (e, tr) => {
        if ((e.key === 'Enter' || e.key === ' ') && e.target === tr) { e.preventDefault(); this.o.onRowClick(this.state.rows[tr.dataset.row]) }
      })
    }
  }

  pages() { return Math.max(1, Math.ceil(this.state.total / this.state.pageSize)) }

  /** Reload (server mode) or re-slice (client mode). Call after filters change. */
  async load({ resetPage = false } = {}) {
    const s = this.state
    if (resetPage) s.page = 1
    if (this.o.fetch) {
      const mine = ++this.seq
      s.loading = true
      this.draw()
      try {
        const res = await this.o.fetch({ page: s.page, page_size: s.pageSize, sort: s.sort?.key, order: s.sort?.order, ...(s.query ? { search: s.query } : {}) })
        if (mine !== this.seq) return
        s.rows = res.items
        s.total = res.total
        s.error = null
        if (s.page > this.pages()) { s.page = this.pages(); return this.load() } // the last row of the last page was removed
      } catch (err) {
        if (mine !== this.seq) return
        s.error = err.message
        s.rows = []
        s.total = 0
      }
      s.loading = false
    } else {
      let rows = this.o.data || []
      if (s.query) rows = rows.filter((r) => this.o.columns.some((c) => String(r[c.key] ?? '').toLowerCase().includes(s.query.toLowerCase())))
      if (s.sort) {
        const dir = s.sort.order === 'asc' ? 1 : -1
        rows = [...rows].sort((a, b) => {
          const x = a[s.sort.key]; const y = b[s.sort.key]
          return (typeof x === 'number' ? x - y : String(x ?? '').localeCompare(String(y ?? ''))) * dir
        })
      }
      s.total = rows.length
      s.rows = rows.slice((s.page - 1) * s.pageSize, s.page * s.pageSize)
      s.loading = false
    }
    this.draw()
  }

  setData(data) { this.o.data = data; this.load({ resetPage: true }) }

  draw() {
    const { columns, onRowClick, caption, empty = {} } = this.o
    const s = this.state
    const body = $('[data-body]', this.el)
    if (s.error) {
      render(body, emptyState({ icon: 'circle-alert', title: "Couldn't load data", description: s.error, compact: true,
        action: btn('Try again', { variant: 'outline', size: 'sm', icon: 'refresh-cw', attrs: 'data-retry' }) }))
    } else {
      const head = columns.map((c) => {
        const active = s.sort?.key === c.key
        const ariaSort = active ? (s.sort.order === 'asc' ? 'ascending' : 'descending') : 'none'
        const label = c.sortable
          ? html`<button type="button" class="sort-btn" data-sort="${c.key}">${c.header}${active ? ico(s.sort.order === 'asc' ? 'arrow-up' : 'arrow-down') : ico('arrow-up-down', 'idle')}</button>`
          : c.header
        return html`<th scope="col" ${c.sortable ? html`aria-sort="${ariaSort}"` : ''}>${label}</th>`
      })
      const rows = s.loading
        ? Array.from({ length: Math.min(s.pageSize, 6) }, () => html`<tr>${columns.map(() => html`<td>${skeleton('sk-line')}</td>`)}</tr>`)
        : s.rows.map((r, i) => html`<tr data-row="${i}" ${onRowClick ? raw('class="clickable" tabindex="0"') : ''}>${columns.map((c) =>
          html`<td data-label="${typeof c.header === 'string' ? c.header : ''}">${c.render ? c.render(r) : r[c.key] ?? '—'}</td>`)}</tr>`)
      render(body, html`<div class="table-scroll" ${onRowClick || columns.some((c) => c.sortable) ? '' : scrollBox(caption)}><table class="table" aria-busy="${String(s.loading)}">
        ${caption ? html`<caption class="sr-only">${caption}</caption>` : ''}
        <thead><tr>${head}</tr></thead><tbody>${rows}</tbody></table></div>
        ${!s.loading && !s.rows.length ? emptyState({ icon: empty.icon || 'inbox', title: empty.title || 'No records found', description: empty.description || 'Try changing your filters or search.', compact: true }) : ''}`)
    }
    const from = s.total ? (s.page - 1) * s.pageSize + 1 : 0
    const to = Math.min(s.page * s.pageSize, s.total)
    $('[data-summary]', this.el).textContent = s.loading ? 'Loading…' : s.total ? `Showing ${from}–${to} of ${s.total}` : 'No results'
    $('[data-pager]', this.el).textContent = `${s.page} / ${this.pages()}`
    $('[data-page="first"]', this.el).disabled = $('[data-page="prev"]', this.el).disabled = s.page <= 1
    $('[data-page="next"]', this.el).disabled = $('[data-page="last"]', this.el).disabled = s.page >= this.pages()
  }
}

// ===========================================================================
// Paged list: long lists of cards or rows that are not a table, a page at a time
// ===========================================================================
/**
 * const list = pagedList(el, { fetch: ({ page, page_size, search }) => ({ items, total }), draw: (items, data) => html``,
 *                              pageSize: 20, search: 'Name or code…', toolbar: html``, empty: { icon, title, description }, after(root, data) })
 * list.load({ resetPage: true }) after a filter changed; list.items() are the rows of the page shown; list.root holds them (bind events there).
 */
export function pagedList(container, { fetch, draw, pageSize = 20, search = '', toolbar = '', empty = {}, skeletons = 3, after }) {
  const s = { page: 1, query: '', items: [], total: 0, seq: 0 }
  render(container, html`${toolbar || search ? html`<div class="toolbar mb-4">${search ? html`<div class="input-group list-search">${ico('search')}<input class="input" type="search" data-list-search aria-label="Search" placeholder="${search}"></div>` : ''}${toolbar}</div>` : ''}
    <div data-list-root>${skeletonRows(skeletons)}</div><div class="list-footer hidden" data-list-foot><p class="muted" aria-live="polite" data-list-sum></p>
      <nav class="pager" aria-label="Pagination">${btn('Previous page', { variant: 'outline', size: 'sm', icon: 'chevron-left', iconOnly: true, attrs: 'data-list-page="-1"' })}
        <span class="pager-label" data-list-pager></span>${btn('Next page', { variant: 'outline', size: 'sm', icon: 'chevron-right', iconOnly: true, attrs: 'data-list-page="1"' })}</nav></div>`)
  const root = $('[data-list-root]', container)
  const foot = $('[data-list-foot]', container)
  const pages = () => Math.max(1, Math.ceil(s.total / pageSize))
  const load = async ({ resetPage = false } = {}) => {
    if (resetPage) s.page = 1
    const mine = ++s.seq
    root.setAttribute('aria-busy', 'true')
    let data
    try { data = await fetch({ page: s.page, page_size: pageSize, ...(s.query ? { search: s.query } : {}) }) } catch (err) {
      if (mine !== s.seq) return
      root.removeAttribute('aria-busy')
      foot.classList.add('hidden')
      return render(root, html`<div class="card">${emptyState({ icon: 'circle-alert', title: "Couldn't load data", description: err.message, compact: true, action: btn('Try again', { variant: 'outline', size: 'sm', icon: 'refresh-cw', attrs: 'data-list-retry' }) })}</div>`)
    }
    if (mine !== s.seq) return
    s.items = data.items
    s.total = data.total
    if (s.page > pages()) { s.page = pages(); return load() }
    root.removeAttribute('aria-busy')
    render(root, s.items.length ? draw(s.items, data) : html`<div class="card">${emptyState({ icon: empty.icon, compact: true, ...(s.query ? { title: 'No match', description: 'Try another search.' } : { title: empty.title || 'Nothing here', description: empty.description }) })}</div>`)
    foot.classList.toggle('hidden', s.total <= pageSize)
    $('[data-list-sum]', foot).textContent = `Showing ${(s.page - 1) * pageSize + 1}–${Math.min(s.page * pageSize, s.total)} of ${formatNumber(s.total)}`
    $('[data-list-pager]', foot).textContent = `${s.page} / ${pages()}`
    $('[data-list-page="-1"]', foot).disabled = s.page <= 1
    $('[data-list-page="1"]', foot).disabled = s.page >= pages()
    after?.(root, data)
  }
  on(foot, 'click', '[data-list-page]', (e, b) => { s.page = Math.min(pages(), Math.max(1, s.page + Number(b.dataset.listPage))); load() })
  on(root, 'click', '[data-list-retry]', () => load())
  const box = $('[data-list-search]', container)
  box?.addEventListener('input', debounce(() => { s.query = box.value.trim(); load({ resetPage: true }) }, 300))
  load()
  return { load, items: () => s.items, root }
}

// ===========================================================================
// Choosing from a long list: the server returns the first matches ({ items, total }) and finds the rest
// ===========================================================================
/**
 * Adds a search box above a <select> when there are more choices than it shows:
 *   searchSelect($('[name=manager_id]', form), { first: people, load: (search) => api.get('/employees', { search }), option: (p) => ({ value: p.id, label: p.full_name }),
 *                                                keep: [{ value: '', label: 'None' }] })
 * `first` is the answer already shown; `keep` are options that are always there (the current value belongs in it too).
 * pick: false leaves the choice to the user instead of selecting the first match.
 */
export function searchSelect(select, { first, load, option, keep = [], label = 'Search by name or code', pick = true }) {
  if (!select || first.total <= first.items.length) return
  const start = select.value
  const box = create(html`<div class="input-group">${ico('search')}<input class="input" type="search" autocomplete="off" aria-label="${label}" aria-controls="${select.id}" placeholder="${label}…"></div>`)
  const note = create(html`<p class="field-hint" aria-live="polite">First ${first.items.length} of ${formatNumber(first.total)}. Search to find the others.</p>`)
  select.before(box)
  select.after(note)
  let seq = 0
  const fill = (data, query) => {
    const found = data.items.map(option)
    const fixed = keep.filter((k) => !found.some((f) => String(f.value) === String(k.value)))
    render(select, html`${[...fixed, ...found].map((o) => html`<option value="${o.value}">${o.label}</option>`)}`)
    const before = select.dataset.chosen ?? start
    select.value = query && found.length && pick ? String(found[0].value) : before // searching means looking for someone else
    if (select.selectedIndex < 0) select.selectedIndex = 0
    if (select.value !== before) select.dispatchEvent(new Event('change', { bubbles: true }))
    note.textContent = !found.length ? 'No match. Try another name or code.'
      : data.total > found.length ? `First ${found.length} of ${formatNumber(data.total)}. Search to find the others.` : `${found.length} match${found.length === 1 ? '' : 'es'}.`
  }
  select.addEventListener('change', () => { select.dataset.chosen = select.value })
  $('input', box).addEventListener('input', debounce(async (e) => {
    const mine = ++seq
    const query = e.target.value.trim()
    try {
      const data = query ? await load(query) : first
      if (mine === seq) fill(data, query)
    } catch (err) { if (mine === seq) note.textContent = err.message }
  }, 300))
}

/**
 * Tick several people in a long list. With a search box when not everyone fits; the people ticked stay chosen while searching.
 * const people = peoplePicker(el, { name: 'emps', legend: 'Employees', load: (search) => ({ items: [{ value, label, hint }], total }) })
 * people.values() -> ['12', '40']
 */
export function peoplePicker(container, { name, legend, load, required = false }) {
  const chosen = new Map()
  render(container, html`<fieldset class="field" data-field="${name}"><legend class="field-label">${legend}${required ? raw('<span class="field-required" aria-hidden="true">*</span>') : ''}</legend>
    <div class="stack-sm"><div class="input-group hidden" data-box>${ico('search')}<input class="input" type="search" autocomplete="off" aria-label="Search by name or code" placeholder="Search by name or code…"></div>
    <div class="chips hidden" data-chosen></div><div class="check-group cols-2" data-options>${skeletonRows(2)}</div></div>
    <p class="field-hint" data-note aria-live="polite"></p><p class="field-error hidden" role="alert"></p></fieldset>`)
  const options = $('[data-options]', container)
  const box = $('[data-box]', container)
  let seq = 0
  const chips_ = () => {
    const el = $('[data-chosen]', container)
    el.classList.toggle('hidden', box.classList.contains('hidden') || !chosen.size)
    render(el, html`${[...chosen].map(([v, l]) => html`<span class="chip">${l}<button type="button" data-unchoose="${v}" aria-label="Remove ${l}">${ico('x')}</button></span>`)}`)
  }
  const find = async (query = '') => {
    const mine = ++seq
    let r
    try { r = await load(query) } catch (err) { if (mine === seq) render(options, alertBox('error', err.message)); return }
    if (mine !== seq) return
    if (r.total > r.items.length) box.classList.remove('hidden')
    render(options, html`${r.items.map((o) => html`<label class="check-item"><input type="checkbox" class="checkbox" name="${name}" value="${o.value}" ${chosen.has(String(o.value)) ? raw('checked') : ''}>
      <span><span class="block bold">${o.label}</span>${o.hint ? html`<span class="block muted text-xs">${o.hint}</span>` : ''}</span></label>`)}`)
    $('[data-note]', container).textContent = !r.items.length ? (query ? 'No match. Try another name or code.' : 'Nobody to choose.')
      : r.total > r.items.length ? `First ${r.items.length} of ${formatNumber(r.total)}. Search to find the others.` : ''
  }
  on(options, 'change', 'input[type=checkbox]', (e, c) => {
    if (c.checked) chosen.set(c.value, $('.bold', c.closest('label')).textContent)
    else chosen.delete(c.value)
    chips_()
  })
  on(container, 'click', '[data-unchoose]', (e, b) => {
    chosen.delete(b.dataset.unchoose)
    const tick = $$('input[type=checkbox]', options).find((c) => c.value === b.dataset.unchoose)
    if (tick) tick.checked = false
    chips_()
  })
  $('input', box).addEventListener('input', debounce((e) => find(e.target.value.trim()), 300))
  find()
  return { values: () => [...chosen.keys()] }
}

// ===========================================================================
// File upload (drag & drop + click, client-side checks, progress)
// ===========================================================================
export function fileUpload(container, { accept = [], maxSizeMB = 10, onUpload, label = 'Upload a file' }) {
  const inputId = uid('file')
  render(container, html`<label class="dropzone" for="${inputId}">
      <span class="dropzone-icon">${ico('cloud-upload')}</span>
      <span class="bold"><span class="text-primary">${label}</span> or drag and drop</span>
      <span class="muted text-xs">${accept.length ? accept.map((a) => a.toUpperCase()).join(', ') : 'Any file'} · up to ${maxSizeMB} MB</span>
      <input id="${inputId}" type="file" class="sr-only" accept="${accept.map((a) => `.${a}`).join(',')}">
    </label><ul class="upload-list" aria-live="polite"></ul>`)
  const zone = $('.dropzone', container)
  const list = $('.upload-list', container)
  const validate = (f) => {
    const ext = f.name.split('.').pop().toLowerCase()
    if (accept.length && !accept.includes(ext)) return `.${ext} files are not allowed`
    if (f.size > maxSizeMB * 1024 * 1024) return `File is larger than ${maxSizeMB} MB`
    if (f.size === 0) return 'File is empty'
    return null
  }
  const handle = async (file) => {
    if (!file) return
    const error = validate(file)
    const item = create(html`<li class="upload-item">${ico(error ? 'circle-alert' : 'file-text')}
      <div class="flex-1 min-w-0"><div class="flex justify-between gap-2"><span class="truncate bold">${file.name}</span></div>
      ${error ? html`<p class="text-xs text-danger" role="alert">${error}</p>`
        : html`<div class="progress" role="progressbar" aria-label="Uploading ${file.name}" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0"><div class="progress-bar"></div></div>`}</div>
      <button type="button" class="btn btn-ghost btn-icon btn-sm" aria-label="Remove ${file.name}">${ico('x')}</button></li>`)
    $('button', item).addEventListener('click', () => item.remove())
    list.appendChild(item)
    if (error || !onUpload) return
    const bar = $('.progress-bar', item)
    const progress = $('.progress', item)
    try {
      await onUpload(file, (pct) => { bar.style.width = `${pct}%`; progress.setAttribute('aria-valuenow', pct) })
      bar.style.width = '100%'
      bar.classList.add('done')
      setTimeout(() => item.remove(), 2500)
    } catch (err) {
      progress.outerHTML = `<p class="text-xs text-danger" role="alert">${esc(err.message)}</p>`
    }
  }
  $('input', container).addEventListener('change', (e) => { handle(e.target.files[0]); e.target.value = '' })
  zone.addEventListener('dragover', (e) => { e.preventDefault(); zone.classList.add('dragging') })
  zone.addEventListener('dragleave', () => zone.classList.remove('dragging'))
  zone.addEventListener('drop', (e) => { e.preventDefault(); zone.classList.remove('dragging'); handle(e.dataTransfer.files[0]) })
}

// ===========================================================================
// Stepper
// ===========================================================================
/** steps: [{ title, description, status: complete|current|upcoming|rejected|skipped, note }] */
export function stepper(steps, { horizontal = false } = {}) {
  const dot = (s, i) => ({ complete: ico('check'), rejected: ico('x'), skipped: ico('minus') }[s.status] || String(i + 1))
  return html`<ol class="stepper ${horizontal ? 'horizontal' : ''}" aria-label="Progress">${steps.map((s, i) =>
    html`<li class="step ${s.status}" ${s.status === 'current' ? raw('aria-current="step"') : ''}>
      <span class="step-dot">${dot(s, i)}</span>
      <div class="min-w-0"><p class="step-title">${s.title}</p>
        ${s.description ? html`<p class="muted text-xs">${s.description}</p>` : ''}
        ${s.note ? html`<div class="step-note">${s.note}</div>` : ''}
        <span class="sr-only">(${s.status})</span></div></li>`)}</ol>`
}
export const stepsFromIndex = (titles, current) =>
  titles.map((t, i) => ({ ...(typeof t === 'string' ? { title: t } : t), status: i < current ? 'complete' : i === current ? 'current' : 'upcoming' }))

// ===========================================================================
// Kanban board (drag & drop + keyboard: Space to pick up, arrows, Space to drop)
// ===========================================================================
/**
 * kanban(container, { columns: [{ id, title, dot }], items: [{ id, column, title, subtitle }],
 *                     onMove: async (item, toColumn, fromColumn) => true | false,
 *                     renderCard: (item) => html``, cardHref: (item) => '#/...', readOnly })
 * The card moves at once; if onMove throws or returns false it moves back
 * (so the board can save through an API and undo on failure).
 */
export function kanban(container, { columns, items, onMove, renderCard, cardHref, readOnly = false }) {
  let dragId = null
  let picked = null // { id, col }
  const live = create(html`<p class="sr-only" aria-live="assertive"></p>`)
  const same = (a, b) => String(a) === String(b)
  const draw = (focusId) => {
    render(container, html`<div class="kanban ${readOnly ? 'readonly' : ''}">${columns.map((col, ci) => {
      const colItems = items.filter((i) => i.column === col.id)
      return html`<section class="kanban-col ${picked?.col === ci ? 'over' : ''}" data-col="${col.id}" aria-label="${col.title}, ${colItems.length} items">
        <div class="kanban-head"><h3>${col.dot ? raw(`<span class="${esc(col.dot)}" aria-hidden="true"></span>`) : ''}${col.title}</h3><span class="kanban-count">${colItems.length}</span></div>
        <ul class="kanban-list">${colItems.length ? colItems.map((it) => {
          const href = cardHref?.(it)
          return html`<li class="kanban-item"><div class="kanban-card ${href ? 'has-link' : ''}" tabindex="0" data-card="${it.id}"
              ${readOnly ? html`role="group" aria-label="${it.title}"` : html`draggable="true" role="button" aria-roledescription="draggable card" aria-pressed="${String(same(picked?.id, it.id))}"`}>
              ${readOnly ? '' : ico('grip-vertical', 'grip')}
              <div class="min-w-0 flex-1">${renderCard ? renderCard(it)
                : html`<p class="truncate bold">${it.title}</p>${it.subtitle ? html`<p class="truncate muted text-xs">${it.subtitle}</p>` : ''}`}</div></div>
            ${href ? html`<a class="kanban-open" href="${href}" aria-label="Open ${it.title}">${ico('external-link')}</a>` : ''}</li>`
        }) : html`<li class="kanban-empty">${readOnly ? 'Empty' : 'Drop here'}</li>`}</ul></section>`
    })}</div>`)
    container.appendChild(live)
    const f = picked?.id ?? focusId
    if (f != null) $(`[data-card="${f}"]`, container)?.focus()
  }
  const move = async (id, colId, keyboard = false) => {
    const it = items.find((i) => same(i.id, id))
    if (!it || it.column === colId) return
    const from = it.column
    it.column = colId
    draw(keyboard ? it.id : undefined)
    const to = columns.find((c) => c.id === colId).title
    try {
      const ok = await onMove?.(it, colId, from)
      if (ok === false) throw new Error('cancelled')
      live.textContent = `${it.title} moved to ${to}`
    } catch {
      it.column = from // undo
      draw(keyboard ? it.id : undefined)
      live.textContent = `${it.title} was not moved`
    }
  }
  if (!readOnly) {
    on(container, 'dragstart', '[data-card]', (e, c) => { dragId = c.dataset.card; c.classList.add('dragging'); e.dataTransfer.effectAllowed = 'move' })
    on(container, 'dragend', '[data-card]', (e, c) => { c.classList.remove('dragging'); dragId = null })
    on(container, 'dragover', '[data-col]', (e, col) => { e.preventDefault(); col.classList.add('over') })
    on(container, 'dragleave', '[data-col]', (e, col) => { if (!col.contains(e.relatedTarget)) col.classList.remove('over') })
    on(container, 'drop', '[data-col]', (e, col) => {
      e.preventDefault()
      col.classList.remove('over')
      if (dragId) move(dragId, col.dataset.col)
      dragId = null
    })
    on(container, 'keydown', '[data-card]', (e, c) => {
      const id = c.dataset.card
      const it = items.find((i) => same(i.id, id))
      if (e.key === ' ' || e.key === 'Enter') {
        e.preventDefault()
        if (!picked) {
          picked = { id, col: columns.findIndex((col) => col.id === it.column) }
          live.textContent = `Picked up ${it.title}. Use left and right arrows, then Space to drop.`
          draw()
        } else {
          const target = columns[picked.col].id
          picked = null
          move(id, target, true)
        }
      } else if (picked && (e.key === 'ArrowRight' || e.key === 'ArrowLeft')) {
        e.preventDefault()
        picked.col = Math.min(columns.length - 1, Math.max(0, picked.col + (e.key === 'ArrowRight' ? 1 : -1)))
        live.textContent = `Over ${columns[picked.col].title}`
        draw()
      } else if (picked && e.key === 'Escape') { picked = null; live.textContent = 'Move cancelled'; draw() }
    })
  }
  draw()
  return { redraw: draw }
}

// ===========================================================================
// Sub-navigation: section links inside a module (e.g. Jobs / Candidates / ...)
// ===========================================================================
/** subnav([{ href: '#/recruitment', label: 'Jobs', icon: 'briefcase' }], '#/recruitment') */
export function subnav(items, activeHref, label = 'Section') {
  return html`<nav class="subnav" aria-label="${label}">${items.map((it) =>
    html`<a href="${it.href}" ${it.href === activeHref ? raw('aria-current="page"') : ''}>${it.icon ? ico(it.icon) : ''}${it.label}</a>`)}</nav>`
}

// ===========================================================================
// Score meter (0-100). Widths use classes, not inline styles (CSP).
// ===========================================================================
export function scoreMeter(score, { label = 'Match' } = {}) {
  if (score == null) return html`<span class="muted text-xs">Not scored</span>`
  const v = Math.max(0, Math.min(100, Math.round(score)))
  const tone = v >= 75 ? 'good' : v >= 50 ? 'fair' : 'low'
  return html`<div class="meter" role="meter" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${v}" aria-label="${label} ${v}%">
    <div class="meter-track"><div class="meter-fill ${tone} pct-${Math.round(v / 5) * 5}"></div></div><span class="meter-value">${v}%</span></div>`
}

// ===========================================================================
// Star ratings: static display and an accessible 1-5 radio-group input
// ===========================================================================
export function stars(value, max = 5) {
  const v = Math.round(Number(value) || 0)
  return html`<span class="stars-static" role="img" aria-label="${Number(value).toFixed(1)} out of ${max}">${Array.from({ length: max }, (_, i) =>
    ico('star', i < v ? 'on' : 'off'))}</span>`
}

/** ratingInput({ name: 'technical', label: 'Technical skills', value: 4 }) - read with form data */
export function ratingInput({ name, label, value = 0, required = false }) {
  const id = uid(`rate-${name}`)
  // Rendered high -> low with row-reverse so CSS can highlight "this and lower" stars.
  return html`<fieldset class="rating" data-field="${name}"><legend>${label}${required ? raw(' <span class="field-required" aria-hidden="true">*</span>') : ''}</legend>
    <div class="rating-stars">${[5, 4, 3, 2, 1].map((n) => html`
      <input type="radio" id="${id}-${n}" name="${name}" value="${n}" ${Number(value) === n ? raw('checked') : ''}>
      <label for="${id}-${n}" title="${n} of 5">${ico('star')}<span class="sr-only">${n} of 5</span></label>`)}</div>
    <p class="field-error hidden" role="alert"></p></fieldset>`
}

// ===========================================================================
// Tag input (skills etc.): Enter or comma adds, Backspace removes, suggestions via <datalist>
// ===========================================================================
/** const tags = tagInput(el, { label, value: ['Python'], suggestions: [...] }); tags.get() -> [...] */
export function tagInput(container, { label, value = [], suggestions = [], placeholder = 'Type and press Enter', name = 'tags', hint = '' }) {
  const id = uid(`tags-${name}`)
  let tags = [...value]
  render(container, html`<div class="field" data-field="${name}">
    ${label ? html`<label class="field-label" for="${id}">${label}</label>` : ''}
    <div class="tag-input" data-tags><span class="chips" data-chips></span>
      <input id="${id}" list="${id}-list" placeholder="${placeholder}" autocomplete="off" aria-describedby="${id}-hint"></div>
    <datalist id="${id}-list">${suggestions.map((s) => html`<option value="${s}"></option>`)}</datalist>
    <p class="field-hint" id="${id}-hint">${hint || 'Press Enter or comma to add. Backspace removes the last one.'}</p>
    <p class="field-error hidden" role="alert"></p></div>`)
  const input = $('input', container)
  const draw = () => render($('[data-chips]', container), html`${tags.map((t, i) =>
    html`<span class="chip">${t}<button type="button" data-remove="${i}" aria-label="Remove ${t}">${ico('x')}</button></span>`)}`)
  const add = (raw_) => {
    for (const part of String(raw_).split(',')) {
      const t = part.trim().replace(/\s+/g, ' ').slice(0, 80)
      if (t && !tags.some((x) => x.toLowerCase() === t.toLowerCase())) tags.push(t)
    }
    input.value = ''
    draw()
  }
  input.addEventListener('keydown', (e) => {
    if ((e.key === 'Enter' || e.key === ',') && input.value.trim()) { e.preventDefault(); add(input.value) } else if (e.key === 'Enter') e.preventDefault()
    else if (e.key === 'Backspace' && !input.value && tags.length) { tags.pop(); draw() }
  })
  input.addEventListener('change', () => { if (suggestions.includes(input.value)) add(input.value) }) // picked from datalist
  input.addEventListener('blur', () => input.value.trim() && add(input.value))
  on(container, 'click', '[data-remove]', (e, b) => { tags.splice(Number(b.dataset.remove), 1); draw(); input.focus() })
  $('[data-tags]', container).addEventListener('click', (e) => { if (e.target === e.currentTarget) input.focus() })
  draw()
  return { get: () => [...tags], set: (v) => { tags = [...v]; draw() } }
}

/** chips(['Python', 'SQL'], { match: [...], miss: [...] }) - read-only skill chips */
export function chips(values = [], { match = [], miss = [], limit = 0 } = {}) {
  const m = new Set(match.map((x) => x.toLowerCase()))
  const x = new Set(miss.map((v) => v.toLowerCase()))
  const shown = limit ? values.slice(0, limit) : values
  return html`<span class="chips">${shown.map((v) => html`<span class="chip ${m.has(v.toLowerCase()) ? 'match' : x.has(v.toLowerCase()) ? 'miss' : ''}">${v}</span>`)}
    ${limit && values.length > limit ? html`<span class="chip">+${values.length - limit}</span>` : ''}</span>`
}

// ===========================================================================
// Timeline (stage history, notes, emails)
// ===========================================================================
/** timeline([{ title, meta, text, icon, tone: 'primary'|'success'|'warning'|'danger'|'info' }]) */
export function timeline(items, { empty = 'Nothing yet.' } = {}) {
  if (!items.length) return html`<p class="muted">${empty}</p>`
  return html`<ol class="timeline">${items.map((it) => html`<li class="timeline-item">
    <span class="timeline-dot tone-${it.tone || 'primary'}">${ico(it.icon || 'clock')}</span>
    <div class="timeline-body"><p class="bold">${it.title}</p>${it.meta ? html`<p class="muted text-xs">${it.meta}</p>` : ''}
      ${it.text ? html`<p class="timeline-text">${it.text}</p>` : ''}</div></li>`)}</ol>`
}

// ===========================================================================
// Checkbox group (multi-select with descriptions)
// ===========================================================================
/** checkboxGroup({ name: 'panel', legend: 'Panel', options: [{ value, label, hint, checked }] }) */
export function checkboxGroup({ name, legend, options, columns = 2, required = false }) {
  return html`<fieldset class="field" data-field="${name}"><legend class="field-label">${legend}${required ? raw('<span class="field-required" aria-hidden="true">*</span>') : ''}</legend>
    <div class="check-group ${columns === 2 ? 'cols-2' : ''}">${options.map((o) => html`<label class="check-item">
      <input type="checkbox" class="checkbox" name="${name}" value="${o.value}" ${o.checked ? raw('checked') : ''}>
      <span><span class="block bold">${o.label}</span>${o.hint ? html`<span class="block muted text-xs">${o.hint}</span>` : ''}</span></label>`)}</div>
    <p class="field-error hidden" role="alert"></p></fieldset>`
}
/** checklist({ name, legend, items: [{ text, done }] }): tick-off list; read it back with checklistValues(). */
export function checklist({ name, legend, items, disabled = false }) {
  return html`<fieldset class="field"><legend class="field-label">${legend}</legend><ul class="checklist">${items.map((it, i) => html`<li class="${it.done ? 'done' : ''}">
    <label class="check-inline"><input type="checkbox" class="checkbox" name="${name}" value="${i}" ${it.done ? raw('checked') : ''} ${disabled ? raw('disabled') : ''}> <span>${it.text}</span></label></li>`)}</ul></fieldset>`
}
export const checklistValues = (root, name, items) => {
  const ticked = new Set($$(`input[name="${name}"]:checked`, root).map((i) => Number(i.value)))
  return items.map((it, i) => ({ text: it.text, done: ticked.has(i) }))
}
export const checkedValues = (root, name) => $$(`input[name="${name}"]:checked`, root).map((i) => i.value)

// ===========================================================================
// File picker: choose one or many files (drag & drop), validated, uploaded later
// ===========================================================================
/** const picker = filePicker(el, { accept: ['pdf','docx'], multiple: true, maxSizeMB: 10 }); picker.files() */
export function filePicker(container, { accept = [], multiple = false, maxSizeMB = 10, label = 'Choose files', maxFiles = 25 } = {}) {
  const inputId = uid('pick')
  let chosen = []
  render(container, html`<label class="dropzone" for="${inputId}">
      <span class="dropzone-icon">${ico('cloud-upload')}</span>
      <span class="bold"><span class="text-primary">${label}</span> or drag and drop</span>
      <span class="muted text-xs">${accept.length ? accept.map((a) => a.toUpperCase()).join(', ') : 'Any file'} · up to ${maxSizeMB} MB${multiple ? ` each · max ${maxFiles} files` : ''}</span>
      <input id="${inputId}" type="file" class="sr-only" ${multiple ? raw('multiple') : ''} accept="${accept.map((a) => `.${a}`).join(',')}">
    </label><ul class="picked" aria-live="polite"></ul>`)
  const list = $('.picked', container)
  const zone = $('.dropzone', container)
  const check = (f) => {
    const ext = f.name.split('.').pop().toLowerCase()
    if (accept.length && !accept.includes(ext)) return `.${ext} files are not allowed`
    if (f.size > maxSizeMB * 1024 * 1024) return `Larger than ${maxSizeMB} MB`
    if (!f.size) return 'File is empty'
    return null
  }
  const draw = () => render(list, html`${chosen.map((c, i) => html`<li>${ico(c.error ? 'circle-alert' : 'file-text')}
      <span class="flex-1 min-w-0"><span class="block truncate bold">${c.file.name}</span>${c.error ? html`<span class="block text-xs error">${c.error}</span>` : ''}</span>
      <button type="button" class="btn btn-ghost btn-icon btn-sm" data-unpick="${i}" aria-label="Remove ${c.file.name}">${ico('x')}</button></li>`)}`)
  const add = (fileList) => {
    const incoming = [...fileList].map((file) => ({ file, error: check(file) }))
    chosen = multiple ? [...chosen, ...incoming].slice(0, maxFiles) : incoming.slice(0, 1)
    draw()
  }
  $('input', container).addEventListener('change', (e) => { add(e.target.files); e.target.value = '' })
  zone.addEventListener('dragover', (e) => { e.preventDefault(); zone.classList.add('dragging') })
  zone.addEventListener('dragleave', () => zone.classList.remove('dragging'))
  zone.addEventListener('drop', (e) => { e.preventDefault(); zone.classList.remove('dragging'); add(e.dataTransfer.files) })
  on(list, 'click', '[data-unpick]', (e, b) => { chosen.splice(Number(b.dataset.unpick), 1); draw() })
  return { files: () => chosen.filter((c) => !c.error).map((c) => c.file), hasErrors: () => chosen.some((c) => c.error), clear: () => { chosen = []; draw() } }
}

// ===========================================================================
// KPI cards with animated counters
// ===========================================================================
/**
 * kpiCard({ label, value, icon, tone, hint, delta: 4.2, href, format })
 * format: number | decimal | percent | percent1 | inr | amount | days | months. invert: a falling value is good (e.g. attrition). deltaUnit: '%' or ' pts'.
 */
export function kpiCard({ label, value, icon: ic, tone = 'primary', hint = '', delta = null, href = '', loading: isLoading = false, format = 'number', invert = false, deltaUnit = '%' }) {
  const inner = html`<div class="kpi-top"><span class="kpi-label">${label}</span>${ic ? html`<span class="kpi-icon tone-${tone}">${ico(ic)}</span>` : ''}</div>
    ${isLoading ? skeleton('sk-kpi')
      : value == null ? html`<p class="kpi-value muted"><span aria-hidden="true">—</span><span class="sr-only">No data</span></p>`
        : html`<p class="kpi-value" data-count="${value}" data-format="${format}">${formatValue(value, format)}</p>`}
    ${delta != null || hint ? html`<div class="kpi-meta">${delta != null ? html`<span class="trend ${(delta >= 0) !== invert || delta === 0 ? 'up' : 'down'}">${ico(delta >= 0 ? 'trending-up' : 'trending-down')}${delta >= 0 ? '+' : ''}${delta}${deltaUnit}</span>` : ''}<span class="muted">${hint}</span></div>` : ''}`
  return href
    ? html`<a class="card card-interactive kpi" href="${href}">${inner}</a>`
    : html`<div class="card kpi">${inner}</div>`
}

/** Animate every [data-count] inside root from 0 to its value. */
export function animateCounters(root) {
  for (const el of $$('[data-count]', root)) {
    const target = Number(el.dataset.count) || 0
    const kind = el.dataset.format || 'number'
    const fmt = (v) => formatValue(kind === 'number' ? Math.round(v) : v, kind)
    if (prefersReducedMotion() || target === 0) { el.textContent = fmt(target); continue }
    el.textContent = fmt(0)
    const start = performance.now()
    const duration = 900
    const step = (now) => {
      const t = Math.min(1, (now - start) / duration)
      el.textContent = fmt(target * (1 - (1 - t) ** 4)) // ease-out
      if (t < 1) requestAnimationFrame(step)
    }
    requestAnimationFrame(step)
  }
}

// ===========================================================================
// Chart wrapper (Chart.js, theme-aware, accessible)
// ===========================================================================
const charts = new Set()
const cssVar = (n) => getComputedStyle(document.documentElement).getPropertyValue(n).trim()
const alpha = (hex, a) => {
  const h = hex.replace('#', '')
  const [r, g, b] = [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16))
  return `rgba(${r}, ${g}, ${b}, ${a})`
}

/**
 * chart(container, { type: 'bar'|'line'|'doughnut', labels, datasets: [{ label, data }], title, horizontal, stacked, format, max, showData })
 * format (axis and tooltip): number | decimal | percent1 | inr | days. showData adds a "Show data" table under the chart.
 * Dataset extras: color 1-5 (fixed palette slot, so a filter never recolours a series), tone 'danger'|'warning'|'success'|'muted' for
 * states, dash (dashed line), band: true (an interval drawn between this series and the next one; not in legend or tooltip),
 * and any Chart.js dataset option. null values leave a gap. Returns { destroy }.
 */
export function chart(container, { type = 'bar', labels = [], datasets = [], title = 'Chart', horizontal = false, stacked = false, format = 'number', max, showData = false }) {
  const empty = datasets.every((d) => !(d.data || []).some((v) => v))
  if (empty) { render(container, emptyState({ icon: 'chart-column', title: 'No data yet', description: 'Data will appear here once records exist.', compact: true })); return { destroy() {} } }
  const fmt = (v) => formatValue(v, format)
  const summary = `${title}: ${labels.map((l, i) => `${l} ${datasets.map((d) => fmt(d.data[i])).join('/')}`).join(', ')}`
  const table = html`<caption class="sr-only">${title}</caption><thead><tr><th scope="col">Label</th>${datasets.map((d) => html`<th scope="col">${d.label}</th>`)}</tr></thead>
    <tbody>${labels.map((l, i) => html`<tr><th scope="row">${l}</th>${datasets.map((d) => html`<td data-label="${d.label}">${showData ? fmt(d.data[i]) : d.data[i]}</td>`)}</tr>`)}</tbody>`
  render(container, html`<div class="chart-box" role="img" aria-label="${summary}"><canvas></canvas></div>
    ${showData ? html`<details class="chart-data"><summary>Show data</summary><div class="table-scroll" ${scrollBox(`${title}: data`)}><table class="table">${table}</table></div></details>` : html`<table class="sr-only">${table}</table>`}`)
  let instance = null
  const build = () => {
    instance?.destroy()
    const palette = [1, 2, 3, 4, 5].map((n) => cssVar(`--chart-${n}`))
    const text = cssVar('--color-text-muted')
    const grid = cssVar('--color-border')
    const arc = type === 'doughnut'
    instance = new window.Chart($('canvas', container), {
      type,
      data: {
        labels,
        datasets: datasets.map((d, i) => {
          const c = d.tone ? cssVar(d.tone === 'muted' ? '--color-border-strong' : `--color-${d.tone}`) : palette[((d.color || i + 1) - 1) % 5]
          if (arc) return { backgroundColor: labels.map((_, j) => palette[j % 5]), borderColor: cssVar('--color-surface'), borderWidth: 2, ...d }
          if (d.band) return { borderColor: 'transparent', backgroundColor: alpha(c, 0.16), fill: '+1', tension: 0.35, pointRadius: 0, pointHoverRadius: 0, ...d }
          if (type === 'line') return { borderColor: c, backgroundColor: alpha(c, 0.12), fill: true, tension: 0.35, pointRadius: labels.length > 18 ? 0 : 3, pointHoverRadius: 5, borderWidth: 2, ...(d.dash ? { borderDash: [6, 4], fill: false } : {}), ...d }
          return { backgroundColor: c, borderRadius: stacked ? 2 : 6, maxBarThickness: 36, ...(stacked ? { borderColor: cssVar('--color-surface'), borderWidth: 1, borderSkipped: false } : {}), ...d }
        }),
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        indexAxis: horizontal ? 'y' : 'x',
        interaction: arc ? undefined : { mode: 'index', intersect: false, axis: horizontal ? 'y' : 'x' },
        animation: prefersReducedMotion() ? false : { duration: 800, easing: 'easeOutQuart' },
        cutout: arc ? '68%' : undefined,
        plugins: {
          legend: { display: arc || datasets.length > 1, position: 'bottom', labels: { color: text, usePointStyle: true, ...(type === 'line' ? { pointStyle: 'line', pointStyleWidth: 26, // line keys, dashed like the line itself
            generateLabels: (c) => window.Chart.defaults.plugins.legend.labels.generateLabels(c).map((l) => ({ ...l, lineDash: c.data.datasets[l.datasetIndex]?.borderDash || [] })) } : { boxWidth: 8 }), padding: 16, filter: (item, data) => arc || !data.datasets[item.datasetIndex]?.noLegend } },
          tooltip: { filter: (item) => !item.dataset.noLegend && item.raw != null, callbacks: { label: (item) => ` ${arc ? item.label : item.dataset.label}: ${fmt(arc ? item.raw : item.parsed[horizontal ? 'x' : 'y'])}` }, backgroundColor: cssVar('--color-surface'), titleColor: cssVar('--color-text'), bodyColor: cssVar('--color-text'), borderColor: grid, borderWidth: 1, padding: 10, cornerRadius: 8 },
        },
        scales: arc ? {} : {
          [horizontal ? 'y' : 'x']: { stacked, grid: { display: false }, ticks: { color: text }, border: { display: false } },
          [horizontal ? 'x' : 'y']: { stacked, beginAtZero: true, max, grid: { color: grid }, ticks: { color: text, maxTicksLimit: horizontal ? 6 : 8, precision: format === 'number' ? 0 : undefined, callback: (v) => fmt(v) }, border: { display: false } },
        },
      },
    })
  }
  build()
  const onTheme = () => build()
  document.addEventListener('themechange', onTheme)
  const handle = { destroy() { instance?.destroy(); document.removeEventListener('themechange', onTheme); charts.delete(handle) } }
  charts.add(handle)
  return handle
}
/** Called by the router when leaving a page. */
export const destroyCharts = () => [...charts].forEach((c) => c.destroy())

// ===========================================================================
// Description list: label/value pairs in a responsive grid
// ===========================================================================
/** descriptionList([['Email', 'a@b.com'], ['Phone', null]], 'cols-3') - empty values show a dash */
export const descriptionList = (pairs, cls = '') =>
  html`<dl class="dl ${cls} stagger">${pairs.map(([k, v]) => html`<div><dt>${k}</dt><dd>${v === 0 ? '0' : v || '—'}</dd></div>`)}</dl>`

// ===========================================================================
// Progress bar (0-100 %, e.g. onboarding completion). Widths use classes, not inline styles (CSP).
// ===========================================================================
/** progressBar(43, { label: 'Onboarding progress' }) - green at 100 % */
export function progressBar(percent, { label = 'Progress', showValue = true } = {}) {
  const v = Math.max(0, Math.min(100, Math.round(Number(percent) || 0)))
  return html`<div class="progress-meter" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${v}" aria-label="${label}">
    <div class="progress-track"><div class="progress-fill ${v === 100 ? 'complete' : ''} pct-${Math.round(v / 5) * 5}"></div></div>
    ${showValue ? html`<span class="progress-value">${v}%</span>` : ''}</div>`
}

// ===========================================================================
// Heatmap: a table where each cell's shade shows a 0..max value (e.g. skill levels). CSS classes only.
// ===========================================================================
/**
 * heatmap({ columns: ['Python', 'SQL'], rows: [{ label: 'Asha Patel', sub: 'EMP0004', values: [4, 0] }], max: 5,
 *           label: 'Skills matrix', legend: ['None', 'Beginner', ..., 'Expert'] })
 */
export function heatmap({ columns, rows, max = 5, label = 'Heatmap', legend = [] }) {
  const level = (v) => Math.max(0, Math.min(5, Math.round((Number(v) || 0) / max * 5)))
  return html`<div class="heatmap-wrap" ${scrollBox(label)}><table class="heatmap" aria-label="${label}"><thead><tr><th scope="col"><span class="sr-only">Name</span></th>
      ${columns.map((c) => html`<th scope="col"><span class="heat-col">${c}</span></th>`)}</tr></thead>
    <tbody>${rows.map((r) => html`<tr><th scope="row"><span class="bold">${r.label}</span>${r.sub ? html`<span class="block muted text-xs">${r.sub}</span>` : ''}</th>
      ${r.values.map((v, i) => html`<td class="heat heat-${level(v)}" title="${columns[i]}: ${legend[v] ?? v}">${v ? v : html`<span class="sr-only">0</span>`}</td>`)}</tr>`)}</tbody></table></div>
    ${legend.length ? html`<p class="heat-legend">${legend.map((l, i) => html`<span><span class="heat heat-${level(i)}" aria-hidden="true">${i || ''}</span>${l}</span>`)}</p>` : ''}`
}

// ===========================================================================
// Month calendar: a read-only month grid (attendance, leave). Tones are CSS classes.
// ===========================================================================
/**
 * monthCalendar({ year, month: 1-12, days: { 'YYYY-MM-DD': { tone, label, title } }, weekStart: 1, label })
 * tone: success | warning | danger | info | muted | primary. Cells are plain text, so it is screen-reader friendly.
 */
export function monthCalendar({ year, month, days = {}, weekStart = 1, label = 'Calendar' }) {
  const first = new Date(year, month - 1, 1)
  const count = new Date(year, month, 0).getDate()
  const names = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat']
  const order = Array.from({ length: 7 }, (_, i) => (i + weekStart) % 7)
  const lead = (first.getDay() - weekStart + 7) % 7
  const today = new Date()
  const iso = (d) => `${year}-${String(month).padStart(2, '0')}-${String(d).padStart(2, '0')}`
  const cells = [...Array(lead).fill(null), ...Array.from({ length: count }, (_, i) => i + 1)]
  while (cells.length % 7) cells.push(null)
  const weeks = Array.from({ length: cells.length / 7 }, (_, w) => cells.slice(w * 7, w * 7 + 7))
  return html`<table class="mcal" aria-label="${label}"><thead><tr>${order.map((d) => html`<th scope="col"><abbr title="${names[d]}">${names[d].slice(0, 2)}</abbr></th>`)}</tr></thead>
    <tbody>${weeks.map((w) => html`<tr>${w.map((d) => {
      if (!d) return html`<td class="mcal-empty"></td>`
      const info = days[iso(d)] || {}
      const isToday = today.getFullYear() === year && today.getMonth() + 1 === month && today.getDate() === d
      return html`<td class="mcal-day ${info.tone ? `tone-${info.tone}` : ''} ${isToday ? 'today' : ''}" ${info.title ? html`title="${info.title}"` : ''}>
        <span class="mcal-num">${d}</span>${info.label ? html`<span class="mcal-label">${info.label}</span>` : ''}</td>`
    })}</tr>`)}</tbody></table>`
}

// ===========================================================================
// Funnel: horizontal bars scaled to the largest step (CSS width classes, no inline styles)
// ===========================================================================
/** funnel([{ label: 'Applied', count: 40, href }], { label: 'Hiring funnel' }) */
export function funnel(steps, { label = 'Funnel' } = {}) {
  const max = Math.max(1, ...steps.map((s) => Number(s.count) || 0))
  return html`<ol class="funnel" aria-label="${label}">${steps.map((s, i) => {
    const pct = Math.round(((Number(s.count) || 0) / max) * 20) * 5
    const name = s.href ? html`<a href="${s.href}">${s.label}</a>` : s.label
    return html`<li class="funnel-row"><span class="funnel-label">${name}</span>
      <span class="funnel-track" aria-hidden="true"><span class="funnel-bar c${(i % 5) + 1} pct-${pct}"></span></span>
      <span class="funnel-value">${formatNumber(s.count || 0)}</span></li>`
  })}</ol>`
}

// ===========================================================================
// Filter bar: period presets, from/to dates and selects, above the charts they scope
// ===========================================================================
const isoDay = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
/** The last n months including the current one: { date_from, date_to } */
export function lastMonths(n, today = new Date()) {
  return { date_from: isoDay(new Date(today.getFullYear(), today.getMonth() - n + 1, 1)), date_to: isoDay(today) }
}
/**
 * filterBar(container, { value: { date_from, date_to, department_id }, selects: [{ name, label, all: 'All departments', options: [{ value, label }] }],
 *                        presets: [3, 6, 12, 24], today: new Date(), onChange(value) })
 * Calls onChange with the complete value; an end date before the start date shows an error instead.
 */
export function filterBar(container, { value, selects = [], presets = [3, 6, 12, 24], today = new Date(), dates = true, onChange }) {
  const id = uid('filters')
  let current = { ...value }
  const presetOf = (v) => presets.find((n) => { const r = lastMonths(n, today); return r.date_from === v.date_from && r.date_to === v.date_to }) || ''
  const draw = () => render(container, html`<form class="filter-bar" role="search" aria-label="Filters">
    ${dates ? html`<label class="toolbar-field" for="${id}-p">Period<select class="select" id="${id}-p" name="preset">${presets.map((n) => html`<option value="${n}" ${presetOf(current) === n ? raw('selected') : ''}>Last ${n} months</option>`)}
        <option value="" ${presetOf(current) ? '' : raw('selected')}>Custom dates</option></select></label>
      <label class="toolbar-field" for="${id}-f">From<input class="input" type="date" id="${id}-f" name="date_from" value="${current.date_from}" max="${isoDay(today)}"></label>
      <label class="toolbar-field" for="${id}-t">To<input class="input" type="date" id="${id}-t" name="date_to" value="${current.date_to}" max="${isoDay(today)}"></label>` : ''}
    ${selects.map((s) => html`<label class="toolbar-field" for="${id}-${s.name}">${s.label}<select class="select" id="${id}-${s.name}" name="${s.name}">
      ${s.all ? html`<option value="">${s.all}</option>` : ''}${s.options.map((o) => html`<option value="${o.value}" ${String(o.value) === String(current[s.name] ?? '') ? raw('selected') : ''}>${o.label}</option>`)}</select></label>`)}
    <div class="filter-actions">${btn('Reset filters', { variant: 'ghost', size: 'sm', icon: 'undo-2', attrs: 'data-reset' })}</div>
    <p class="field-error hidden" role="alert" data-filter-error></p></form>`)
  draw()
  const emit = () => onChange?.({ ...current })
  on(container, 'submit', 'form', (e) => e.preventDefault())
  on(container, 'change', 'select, input', (e, el) => {
    const next = { ...current, [el.name]: el.value }
    if (el.name === 'preset') {
      delete next.preset
      if (!el.value) return
      Object.assign(next, lastMonths(Number(el.value), today))
    }
    const bad = dates && (!next.date_from || !next.date_to || next.date_from > next.date_to)
    const error = $('[data-filter-error]', container)
    error.classList.toggle('hidden', !bad)
    if (bad) { error.innerHTML = icon('circle-alert') + 'The end date must be on or after the start date.'; return }
    current = next
    const focus = el.name
    draw()
    $(`[name="${focus}"]`, container)?.focus()
    emit()
  })
  on(container, 'click', '[data-reset]', () => {
    current = { ...value, ...(dates ? lastMonths(12, today) : {}), ...Object.fromEntries(selects.map((s) => [s.name, s.reset ?? ''])) }
    draw()
    emit()
  })
  return { get: () => ({ ...current }) }
}

// ===========================================================================
// Simple table: static rows with column headings; stacked cards on phones
// ===========================================================================
/** Attributes for a box that scrolls sideways without links or buttons in it, so the keyboard can reach and scroll it. */
export const scrollBox = (label) => html`role="region" tabindex="0" aria-label="${label || 'Table'}"`

/** simpleTable({ caption, columns: [{ header, key | render(row), amount: true }], rows, empty: 'Nothing here' }) */
export function simpleTable({ caption, columns, rows, empty = 'No data' }) {
  if (!rows.length) return html`<p class="muted card-pad">${empty}</p>`
  return html`<div class="table-scroll" ${scrollBox(caption)}><table class="table"><caption class="sr-only">${caption}</caption><thead><tr>${columns.map((c) => html`<th scope="col" class="${c.amount ? 'amount' : ''}">${c.header}</th>`)}</tr></thead>
    <tbody>${rows.map((r) => html`<tr>${columns.map((c) => html`<td data-label="${c.header}" class="${c.amount ? 'amount' : ''}">${c.render ? c.render(r) : r[c.key] ?? '—'}</td>`)}</tr>`)}</tbody></table></div>`
}

// ===========================================================================
// Factor bars: what pushes a score up (right) or down (left). Widths use classes, not inline styles (CSP).
// ===========================================================================
/** factorBars([{ text: 'No pay increase for 2 years', value: 0.6 }], { up: 'Raises the risk', down: 'Lowers the risk' }) */
export function factorBars(factors, { up = 'Raises', down = 'Lowers', label = 'Factors' } = {}) {
  const peak = Math.max(0.0001, ...factors.map((f) => Math.abs(f.value)))
  const width = (v) => `pct-${Math.max(5, Math.round((Math.abs(v) / peak) * 20) * 5)}`
  return html`<div class="factors"><p class="factor-legend" aria-hidden="true"><span class="f-down">${ico('arrow-left')}${down}</span><span class="f-up">${up}${ico('arrow-right')}</span></p>
    <ul aria-label="${label}">${factors.map((f) => html`<li class="factor"><span class="factor-text">${f.text}<span class="sr-only"> (${f.value > 0 ? up : f.value < 0 ? down : 'no effect'})</span></span>
      <span class="factor-track" aria-hidden="true"><span class="factor-half left">${f.value < 0 ? html`<span class="factor-bar f-down ${width(f.value)}"></span>` : ''}</span>
        <span class="factor-half">${f.value > 0 ? html`<span class="factor-bar f-up ${width(f.value)}"></span>` : ''}</span></span></li>`)}</ul></div>`
}

/** riskBadge('high') - always icon + word, never colour alone */
const RISK = { high: ['High', 'danger', 'triangle-alert'], medium: ['Medium', 'warning', 'circle-alert'], low: ['Low', 'success', 'circle-check'] }
export const riskBadge = (band) => { const [t, v, i] = RISK[band] || ['Unknown', 'secondary', 'info']; return badge(t, v, { icon: i }) }
