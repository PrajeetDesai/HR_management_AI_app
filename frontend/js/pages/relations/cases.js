/** Issue handling (6.8), conflict resolution (6.9) and retention efforts (6.10) - HR and managers. */
import { api } from '../../api.js'
import { $, formData, html, on, render } from '../../dom.js'
import { formatDate, formatDateTime } from '../../format.js'
import { alertBox, badge, btn, emptyState, field, ico, openDrawer, setFieldErrors, skeletonRows, tabs, timeline, toast, withBusy } from '../../ui.js'
import { choosePeople } from '../people.js'
import { R, heading, label, priority, status } from './common.js'

const KINDS = [{ id: 'issue', label: 'Issues', icon: 'circle-alert' }, { id: 'conflict', label: 'Conflicts', icon: 'gavel' }, { id: 'retention', label: 'Retention', icon: 'handshake' }]

export async function casesPage(main) {
  render(main, html`${heading('Cases', 'Employee issues, conflicts between people, and efforts to keep valued staff.', '', '#/employee-relations/cases')}<div data-tabs></div>`)
  tabs($('[data-tabs]', main), { tabs: KINDS, onChange: (id, panel) => list(panel, id) })
}

async function list(panel, kind) {
  render(panel, html`<div class="toolbar mb-4">${btn(`New ${label(kind)} case`, { icon: 'plus', attrs: 'data-new' })}</div><div data-root>${skeletonRows(3)}</div>`)
  const root = $('[data-root]', panel)
  let rows = []
  const load = async () => {
    try { rows = await api.get(`${R}/cases`, { kind }) } catch (err) { return render(root, alertBox('error', err.message)) }
    render(root, rows.length ? html`<div class="card"><ul class="list-divided">${rows.map((c) => html`<li class="list-row wrap"><div class="flex-1 min-w-0"><p class="bold">${c.title}</p>
        <p class="muted text-xs">${c.employees.map((e) => e.full_name).join(', ') || 'No one named'} · owner ${c.owner?.full_name || '—'}${c.due_date ? ` · due ${formatDate(c.due_date)}` : ''}</p></div>
        ${c.overdue ? badge('Overdue', 'danger') : ''}${priority(c.priority)}${status(c.status)}${btn(`Open ${c.title}`, { variant: 'ghost', size: 'sm', icon: 'eye', iconOnly: true, attrs: `data-open="${c.id}"` })}</li>`)}</ul></div>`
      : html`<div class="card">${emptyState({ icon: 'gavel', title: 'No cases', description: 'Record a case to track it to an outcome.', compact: true })}</div>`)
  }
  $('[data-new]', panel).addEventListener('click', () => {
    const d = openDrawer({ title: `New ${label(kind)} case`, body: html`<form id="case-form" class="stack" novalidate>${field({ label: 'Title', name: 'title', required: true })}
      ${field({ label: 'Details', name: 'description', type: 'textarea', attrs: 'rows="3"' })}<div class="grid-2">
      ${field({ label: 'Priority', name: 'priority', type: 'select', value: 'medium', options: ['high', 'medium', 'low'].map((p) => ({ value: p, label: label(p) })) })}${field({ label: 'Due', name: 'due_date', type: 'date' })}</div>
      <div data-people></div><div data-error></div></form>`,
      footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Create case', { type: 'submit', icon: 'plus', attrs: 'form="case-form"' })}` })
    const f = $('#case-form', d.body)
    const people = choosePeople($('[data-people]', f), { name: 'emps', legend: 'People involved' })
    f.addEventListener('submit', (e) => {
      e.preventDefault()
      const v = formData(f)
      if (!v.title) return setFieldErrors(f, { title: 'Enter a title' })
      withBusy($('button[type=submit]', d.el), async () => {
        try { await api.post(`${R}/cases`, { kind, title: v.title, description: v.description || '', priority: v.priority, due_date: v.due_date || null, employee_ids: people.values() }); d.close(); toast.success('Case created'); load() } catch (err) { render($('[data-error]', f), alertBox('error', 'Not created', err.message)) }
      })
    })
  })
  on(root, 'click', '[data-open]', (e, b) => detail(rows.find((c) => String(c.id) === b.dataset.open), load))
  load()
}

function detail(c, done) {
  const d = openDrawer({ title: c.title, body: html`<div class="stack" data-root></div>` })
  const draw = (x) => {
    render($('[data-root]', d.body), html`<div class="flex wrap gap-2">${status(x.status)}${priority(x.priority)}${x.overdue ? badge('Overdue', 'danger') : ''}</div>
      ${x.description ? html`<p class="pre">${x.description}</p>` : ''}<p class="muted text-sm">${ico('users')} ${x.employees.map((e) => e.full_name).join(', ') || '—'}</p>
      <form class="stack q-card" novalidate data-f><div class="grid-2">${field({ label: 'Status', name: 'status', type: 'select', value: x.status, options: ['open', 'in_progress', 'resolved', 'closed'].map((s) => ({ value: s, label: label(s) })) })}
        ${field({ label: 'Due', name: 'due_date', type: 'date', value: x.due_date || '' })}</div>${field({ label: 'Outcome', name: 'outcome', type: 'textarea', value: x.outcome, attrs: 'rows="2"', hint: 'Required to resolve.' })}
        <div>${btn('Save', { type: 'submit', icon: 'save' })}</div></form>
      <section><p class="field-label mb-4">Notes</p>${timeline(x.notes.map((n) => ({ title: n.author || '—', meta: formatDateTime(n.created_at), text: n.body, icon: 'message-square' })), { empty: 'No notes yet.' })}
        <form class="stack-sm mt-4" novalidate data-n>${field({ label: 'Add a note', name: 'body', type: 'textarea', attrs: 'rows="2"' })}<div>${btn('Add note', { type: 'submit', size: 'sm' })}</div></form></section>`)
    $('[data-f]', d.body).addEventListener('submit', (e) => {
      e.preventDefault()
      const v = formData(e.currentTarget)
      withBusy($('button[type=submit]', e.currentTarget), async () => {
        try { draw(await api.patch(`${R}/cases/${c.id}`, { status: v.status, due_date: v.due_date || null, outcome: v.outcome || '' })); toast.success('Case updated'); done() } catch (err) { setFieldErrors(e.currentTarget, { outcome: err.message }) }
      })
    })
    $('[data-n]', d.body).addEventListener('submit', (e) => {
      e.preventDefault()
      const body = formData(e.currentTarget).body
      if (!body) return setFieldErrors(e.currentTarget, { body: 'Write a note' })
      withBusy($('button[type=submit]', e.currentTarget), async () => { try { draw(await api.post(`${R}/cases/${c.id}/notes`, { body })) } catch (err) { toast.error('Not added', err.message) } })
    })
  }
  draw(c)
}
