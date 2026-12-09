/**
 * Quick search (Ctrl+K or "/"): jump to a page, a person or an action from the keyboard.
 * A native modal <dialog> with the combobox + listbox pattern: arrow keys move, Enter opens, Esc closes.
 */
import { api } from './api.js'
import { auth } from './auth.js'
import { $, $$, create, debounce, html, render, uid } from './dom.js'
import { avatar, ico } from './ui.js'

let open = null // the dialog while it is shown

/** How well text matches the query: 0 starts with it, 1 a word starts with it, 2 contains it,
 * 3 has its letters in order ("atpay" finds "Attendance & Payroll"), -1 no match. */
const score = (text, q) => {
  const t = text.toLowerCase()
  const at = t.indexOf(q)
  if (at === 0) return 0
  if (at > 0) return t[at - 1] === ' ' ? 1 : 2
  let i = 0
  for (const ch of q) { i = t.indexOf(ch, i); if (i < 0) return -1; i += 1 }
  return 3
}

/**
 * openPalette({ pages: [{ label, to, icon, group }], actions: [{ label, icon, run, hint }] })
 * People come from GET /employees when the user may see employees.
 */
export function openPalette({ pages = [], actions = [] } = {}) {
  if (open) return
  const listId = uid('pal-list')
  const dlg = create(html`<dialog class="palette" aria-label="Quick search">
    <div class="palette-box">
      <div class="palette-input">${ico('search')}
        <input type="text" role="combobox" aria-expanded="true" aria-controls="${listId}" aria-autocomplete="list"
          aria-label="Search pages, people and actions" placeholder="Search pages, people and actions…" autocomplete="off" spellcheck="false">
        <kbd aria-hidden="true">Esc</kbd></div>
      <div class="palette-list" id="${listId}" role="listbox" aria-label="Results"></div>
      <div class="palette-foot" aria-hidden="true"><span><kbd>↑</kbd><kbd>↓</kbd> move</span><span><kbd>Enter</kbd> open</span><span><kbd>Esc</kbd> close</span></div>
    </div></dialog>`)
  document.body.appendChild(dlg)
  open = dlg
  const input = $('input', dlg)
  const list = $('[role=listbox]', dlg)
  let options = [] // [{ label, sub, icon|person, run }]
  let people = []
  let active = 0
  let query = ''
  let asked = 0

  const close = () => { if (dlg.open) dlg.close() }
  dlg.addEventListener('close', () => { dlg.remove(); open = null })
  dlg.addEventListener('click', (e) => { if (e.target === dlg) close() }) // click on the backdrop

  const draw = () => {
    const q = query.trim().toLowerCase()
    const pick = (items) => (q ? items.map((x) => [score(x.label, q), x]).filter(([s]) => s >= 0)
      .sort((a, b) => a[0] - b[0]).map(([, x]) => x).slice(0, 6) : items)
    const groups = [
      ['People', people.map((p) => ({ label: p.full_name, sub: [p.employee_code, p.designation?.name].filter(Boolean).join(' · '), person: p.full_name, photo: p.photo_url,
        run: () => { window.location.hash = `#/employees/${p.id}` } }))],
      ['Pages', pick(pages).map((p) => ({ label: p.label, sub: p.group, icon: p.icon, run: () => { window.location.hash = `#${p.to}` } }))],
      ['Actions', pick(actions).map((a) => ({ label: a.label, sub: a.hint, icon: a.icon, run: a.run }))],
    ].filter(([, items]) => items.length)
    options = groups.flatMap(([, items]) => items)
    active = Math.min(active, Math.max(options.length - 1, 0))
    let n = -1
    render(list, options.length ? html`${groups.map(([title, items]) => {
      const gid = uid('pal-g')
      return html`<div role="group" aria-labelledby="${gid}"><p class="pal-group" id="${gid}">${title}</p>${items.map((o) => {
        n += 1
        return html`<div class="pal-opt" role="option" id="${listId}-${n}" data-idx="${n}" aria-selected="${n === active}">
          ${o.person ? avatar(o.person, 'sm', o.photo) : html`<span class="pal-ico">${ico(o.icon || 'arrow-right')}</span>`}
          <span class="min-w-0"><span class="block truncate bold">${o.label}</span>${o.sub ? html`<span class="pal-sub block truncate">${o.sub}</span>` : ''}</span>
          <span class="pal-go" aria-hidden="true">${ico('arrow-right')}</span></div>`
      })}</div>`
    })}` : html`<p class="pal-empty">No results for “${query.trim()}”.</p>`)
    sync()
  }
  const sync = () => {
    $$('[role=option]', list).forEach((el) => el.setAttribute('aria-selected', String(Number(el.dataset.idx) === active)))
    const current = $(`[data-idx="${active}"]`, list)
    if (current) { input.setAttribute('aria-activedescendant', current.id); current.scrollIntoView({ block: 'nearest' }) } else input.removeAttribute('aria-activedescendant')
  }
  const choose = (i) => { const o = options[i]; if (!o) return; close(); o.run() }

  const findPeople = debounce(async (q) => {
    const mine = ++asked
    if (q.length < 2 || !auth.can('employees')) { people = []; draw(); return }
    try {
      const { items } = await api.get('/employees', { search: q, page_size: 6 })
      if (mine === asked && dlg.isConnected) { people = items; draw() }
    } catch { /* people are optional: pages and actions still work */ }
  }, 180)

  input.addEventListener('input', () => { query = input.value; active = 0; draw(); findPeople(query.trim()) })
  input.addEventListener('keydown', (e) => {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault()
      if (options.length) active = (active + (e.key === 'ArrowDown' ? 1 : -1) + options.length) % options.length
      sync()
    } else if (e.key === 'Enter') { e.preventDefault(); choose(active) }
  })
  list.addEventListener('mousemove', (e) => {
    const el = e.target.closest('[role=option]')
    if (el && Number(el.dataset.idx) !== active) { active = Number(el.dataset.idx); sync() }
  })
  list.addEventListener('click', (e) => { const el = e.target.closest('[role=option]'); if (el) choose(Number(el.dataset.idx)) })

  draw()
  dlg.showModal()
  input.focus()
}

/** Ctrl+K / Cmd+K anywhere, or "/" outside a text field, opens the search. */
export function bindPaletteKeys(getOptions) {
  document.addEventListener('keydown', (e) => {
    if (!auth.user || !document.querySelector('#sidebar')) return
    const typing = e.target.closest?.('input, textarea, select, [contenteditable="true"]')
    if (((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') || (e.key === '/' && !typing && !e.ctrlKey && !e.metaKey && !e.altKey)) {
      if (document.querySelector('dialog[open]:not(.palette)')) return // another dialog is in charge
      e.preventDefault()
      openPalette(getOptions())
    }
  })
  document.addEventListener('click', (e) => { if (e.target.closest?.('[data-open-palette]')) openPalette(getOptions()) })
}
