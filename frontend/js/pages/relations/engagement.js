/** Performance feedback (6.2) and engagement events (6.4). */
import { api } from '../../api.js'
import { auth } from '../../auth.js'
import { $, formData, html, on, render } from '../../dom.js'
import { formatDate, formatDateTime, formatCurrency } from '../../format.js'
import { alertBox, badge, btn, emptyState, field, ico, openDrawer, setFieldErrors, skeletonRows, tabs, toast, withBusy } from '../../ui.js'
import { choosePerson, colleagues } from '../people.js'
import { R, can, heading, isHR, isStaff, label, status } from './common.js'

const KIND = { praise: ['Praise', 'success'], improvement: ['To improve', 'warning'], general: ['General', 'secondary'] }

export async function engagementPage(main) {
  render(main, html`${heading('Feedback & events', 'Recognise colleagues, share feedback and join company events.', can('create') ? btn('Give feedback', { icon: 'message-square', attrs: 'data-fb' }) : '', '#/employee-relations/engagement')}<div data-tabs></div>`)
  const items = [auth.user.employee_id && { id: 'received', label: 'Feedback for me', icon: 'user' }, { id: 'given', label: 'Feedback I gave', icon: 'send' },
    isStaff() && { id: 'team', label: 'Team feedback', icon: 'users' }, { id: 'events', label: 'Events', icon: 'party-popper' }].filter(Boolean)
  const t = tabs($('[data-tabs]', main), { tabs: items, onChange: (id, panel) => (id === 'events' ? events(panel) : feedback(panel, id)) })
  $('[data-fb]', main)?.addEventListener('click', async () => {
    const who = await choosePerson({ load: colleagues, skip: (p) => p.id === auth.user.employee_id, option: (p) => ({ value: p.id, label: `${p.full_name}${p.department ? ` · ${p.department}` : ''}` }) })
    const d = openDrawer({ title: 'Give feedback', body: html`<form id="fb-form" class="stack" novalidate>
      ${field({ label: 'About', name: 'employee_id', type: 'select', options: who.options })}
      ${field({ label: 'Type', name: 'kind', type: 'select', options: Object.entries(KIND).map(([value, [l]]) => ({ value, label: l })) })}
      ${field({ label: 'Feedback', name: 'text', type: 'textarea', required: true, attrs: 'rows="4"', hint: 'Be specific: what happened and its impact.' })}
      <label class="check-inline"><input type="checkbox" class="checkbox" name="shared" checked> Share with the employee (untick to keep it for their manager and HR)</label><div data-error></div></form>`,
      footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Send feedback', { type: 'submit', icon: 'send', attrs: 'form="fb-form"' })}` })
    const f = $('#fb-form', d.body)
    who.bind($('[name=employee_id]', f))
    f.addEventListener('submit', (e) => {
      e.preventDefault()
      const v = formData(f)
      if (!v.text || v.text.length < 3) return setFieldErrors(f, { text: 'Write your feedback' })
      withBusy($('button[type=submit]', d.el), async () => {
        try { await api.post(`${R}/feedback`, { employee_id: Number(v.employee_id), kind: v.kind, text: v.text, shared: f.elements.shared.checked }); d.close(); toast.success('Feedback sent'); t.select('given') } catch (err) { render($('[data-error]', f), alertBox('error', 'Not sent', err.message)) }
      })
    })
  })
}

async function feedback(panel, view) {
  render(panel, skeletonRows(3))
  let rows
  try { rows = await api.get(`${R}/feedback`, { view }) } catch (err) { return render(panel, alertBox('error', err.message)) }
  render(panel, rows.length ? html`<div class="card"><ul class="list-divided">${rows.map((f) => html`<li class="list-row items-start wrap">
      <span class="icon-tile tone-${f.kind === 'praise' ? 'success' : f.kind === 'improvement' ? 'warning' : 'info'}">${ico(f.kind === 'praise' ? 'star' : 'message-square')}</span>
      <div class="flex-1 min-w-0"><p class="bold">${view === 'received' ? f.giver || 'A colleague' : f.employee.full_name}</p><p class="pre text-sm">${f.text}</p>
        <p class="muted text-xs">${formatDateTime(f.created_at)}${view !== 'received' && f.giver ? ` · from ${f.giver}` : ''}${f.shared ? '' : ' · not shared with the employee'}</p></div>${badge(...KIND[f.kind])}</li>`)}</ul></div>`
    : html`<div class="card">${emptyState({ icon: 'message-square', title: 'No feedback yet', description: 'Feedback you give and receive appears here.', compact: true })}</div>`)
}

async function events(panel) {
  render(panel, html`${isHR() ? html`<div class="toolbar mb-4">${btn('New event', { icon: 'plus', attrs: 'data-new' })}</div>` : ''}<div data-root>${skeletonRows(2)}</div>`)
  const root = $('[data-root]', panel)
  let rows = []
  const load = async () => {
    try { rows = await api.get(`${R}/events`) } catch (err) { return render(root, alertBox('error', err.message)) }
    render(root, rows.length ? html`<div class="grid-2 stagger">${rows.map((e) => html`<section class="card card-pad stack-sm"><div class="offer-head"><h2 class="card-title">${ico('party-popper')} ${e.title}</h2>${status(e.status)}</div>
      <p class="muted text-sm">${formatDate(e.event_date)}${e.location ? ` · ${e.location}` : ''}${isHR() && e.budget ? ` · budget ${formatCurrency(e.budget)}` : ''}</p><p class="text-sm">${e.description}</p>
      <p class="text-xs">${e.going} going · ${e.maybe} maybe${e.my_rsvp ? html` · you: <strong>${label(e.my_rsvp)}</strong>` : ''}</p>
      ${e.status === 'planned' && auth.user.employee_id ? html`<div class="toolbar">${['yes', 'maybe', 'no'].map((r) => btn(r === 'yes' ? 'Going' : label(r), { size: 'sm', variant: e.my_rsvp === r ? 'primary' : 'outline', attrs: `data-rsvp="${e.id}" data-r="${r}" aria-pressed="${e.my_rsvp === r}"` }))}
        ${isHR() ? btn('Edit', { size: 'sm', variant: 'ghost', icon: 'pencil', attrs: `data-edit="${e.id}"` }) : ''}</div>` : ''}</section>`)}</div>`
      : html`<div class="card">${emptyState({ icon: 'party-popper', title: 'No events', description: 'Engagement events appear here.' })}</div>`)
  }
  const form = (ev) => {
    const d = openDrawer({ title: ev ? 'Edit event' : 'New event', body: html`<form id="ev-form" class="stack" novalidate>${field({ label: 'Title', name: 'title', value: ev?.title, required: true })}
      <div class="grid-2">${field({ label: 'Date', name: 'event_date', type: 'date', value: ev?.event_date, required: true })}${field({ label: 'Budget (₹)', name: 'budget', type: 'number', value: ev?.budget ?? '' })}</div>
      ${field({ label: 'Location', name: 'location', value: ev?.location })}${field({ label: 'Description', name: 'description', type: 'textarea', value: ev?.description, attrs: 'rows="3"' })}
      ${field({ label: 'Status', name: 'status', type: 'select', value: ev?.status || 'planned', options: ['planned', 'done', 'cancelled'].map((s) => ({ value: s, label: label(s) })) })}<div data-error></div></form>`,
      footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Save', { type: 'submit', icon: 'save', attrs: 'form="ev-form"' })}` })
    const f = $('#ev-form', d.body)
    f.addEventListener('submit', (e) => {
      e.preventDefault()
      const v = formData(f)
      if (!v.title || !v.event_date) return setFieldErrors(f, { title: v.title ? '' : 'Name the event', event_date: v.event_date ? '' : 'Pick the date' })
      const body = { title: v.title, event_date: v.event_date, budget: v.budget ? Number(v.budget) : null, location: v.location || null, description: v.description || '', status: v.status }
      withBusy($('button[type=submit]', d.el), async () => {
        try { ev ? await api.put(`${R}/events/${ev.id}`, body) : await api.post(`${R}/events`, body); d.close(); toast.success('Event saved'); load() } catch (err) { render($('[data-error]', f), alertBox('error', 'Not saved', err.message)) }
      })
    })
  }
  $('[data-new]', panel)?.addEventListener('click', () => form(null))
  on(root, 'click', '[data-edit]', (e, b) => form(rows.find((x) => String(x.id) === b.dataset.edit)))
  on(root, 'click', '[data-rsvp]', (e, b) => withBusy(b, async () => { try { await api.post(`${R}/events/${b.dataset.rsvp}/rsvp`, { rsvp: b.dataset.r }); toast.success('RSVP saved'); load() } catch (err) { toast.error('Not saved', err.message) } }))
  load()
}
