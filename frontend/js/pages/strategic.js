/**
 * Strategic registers (8.1, 8.2, 8.5 - 8.7): record, notes, owner, status and due date.
 * Vendor coordination (8.3) and panel coordination (8.4) reuse the Recruitment screens.
 */
import { api } from '../api.js'
import { $, formData, html, on, render } from '../dom.js'
import { formatDate, formatDateTime } from '../format.js'
import { alertBox, badge, btn, emptyState, field, ico, openDrawer, pageHeader, setFieldErrors, skeletonRows, tabs, timeline, toast, withBusy } from '../ui.js'
import { auth } from '../auth.js'

const KINDS = {
  stakeholder: { label: 'Stakeholders', icon: 'network', item: 'stakeholder', fields: [['organisation', 'Organisation'], ['role', 'Role / interest'], ['cadence', 'Meeting cadence']] },
  plan: { label: 'Strategic plans', icon: 'flag', item: 'plan', fields: [['objective', 'Objective'], ['kpi', 'Success measure']] },
  decision: { label: 'Decision log', icon: 'gavel', item: 'decision', fields: [['decision', 'Decision'], ['rationale', 'Rationale'], ['alternatives', 'Alternatives considered']] },
  retention_strategy: { label: 'Retention strategy', icon: 'handshake', item: 'retention strategy', fields: [['target_group', 'Target group'], ['measure', 'Measure of success']] },
  conflict: { label: 'Conflict management', icon: 'scale', item: 'conflict', fields: [['parties', 'Parties'], ['approach', 'Approach']] },
}
const ST = { open: ['Open', 'warning'], in_progress: ['In progress', 'info'], on_hold: ['On hold', 'secondary'], done: ['Done', 'success'], cancelled: ['Cancelled', 'secondary'] }

export async function strategicPage(main, params, query = {}) {
  render(main, html`${pageHeader('Strategic', 'Stakeholders, plans, decisions, retention strategy and conflict management in one place.')}<div data-tabs>${skeletonRows(3)}</div>`)
  const host = $('[data-tabs]', main)
  let kinds
  try { kinds = await api.get('/strategic/kinds') } catch (err) { return render(host, alertBox('error', err.message)) }
  if (!host.isConnected) return
  const editable = Object.fromEntries(kinds.map((k) => [k.kind, k.can_edit]))
  const items = [...kinds.map((k) => ({ id: k.kind, label: KINDS[k.kind].label, icon: KINDS[k.kind].icon })), auth.can('recruitment') && { id: 'links', label: 'Vendors & panels', icon: 'building-2' }].filter(Boolean)
  if (!items.length) return render(host, html`<div class="card">${emptyState({ icon: 'flag', title: 'Nothing to show', description: 'Strategic registers are kept by HR, Admin and managers.' })}</div>`)
  tabs(host, { tabs: items, active: query.tab, onChange: (id, panel) => (id === 'links' ? links(panel) : register(panel, id, editable[id])) })
}

function links(panel) {
  render(panel, html`<div class="grid-2"><a class="card card-interactive card-pad" href="#/recruitment/vendors"><p class="card-title">${ico('building-2')} Vendor coordination</p>
      <p class="card-desc">Recruitment agencies, contacts, submissions and notes (Recruitment → Vendors).</p></a>
    <a class="card card-interactive card-pad" href="#/recruitment"><p class="card-title">${ico('user-cog')} Panel coordination</p>
      <p class="card-desc">Interview panels and availability are on each job's Panel tab (Recruitment → Jobs).</p></a></div>`)
}

async function register(panel, kind, canEdit) {
  const k = KINDS[kind]
  render(panel, html`${canEdit ? html`<div class="toolbar mb-4">${btn(`New ${k.item}`, { icon: 'plus', attrs: 'data-new' })}</div>` : ''}<div data-root>${skeletonRows(3)}</div>`)
  const root = $('[data-root]', panel)
  let rows = []
  const load = async () => {
    try { rows = await api.get('/strategic/items', { kind }) } catch (err) { return render(root, alertBox('error', err.message)) }
    render(root, rows.length ? html`<div class="card"><ul class="list-divided">${rows.map((i) => html`<li class="list-row wrap"><div class="flex-1 min-w-0"><p class="bold">${i.title}</p>
        <p class="muted text-xs">${k.fields.map(([f, l]) => i.details[f] ? `${l}: ${i.details[f]}` : '').filter(Boolean).join(' · ')}</p>
        <p class="muted text-xs">Owner ${i.owner?.full_name || '—'}${i.due_date ? ` · due ${formatDate(i.due_date)}` : ''} · ${i.notes.length} note(s)</p></div>
        ${i.overdue ? badge('Overdue', 'danger') : ''}${badge(...ST[i.status], { dot: true })}${btn(`Open ${i.title}`, { variant: 'ghost', size: 'sm', icon: 'eye', iconOnly: true, attrs: `data-open="${i.id}"` })}</li>`)}</ul></div>`
      : html`<div class="card">${emptyState({ icon: k.icon, title: `No ${k.label.toLowerCase()} yet`, description: canEdit ? `Add the first ${k.item}.` : 'Nothing recorded yet.', compact: true })}</div>`)
  }
  const form = (i) => {
    const d = openDrawer({ title: i ? i.title : `New ${k.item}`, body: html`<div class="stack"><form id="st-form" class="stack" novalidate>
      ${field({ label: 'Title', name: 'title', value: i?.title, required: true })}${k.fields.map(([f, l]) => field({ label: l, name: `d_${f}`, value: i?.details[f] || '' }))}
      ${field({ label: 'Notes / description', name: 'description', type: 'textarea', value: i?.description, attrs: 'rows="3"' })}
      <div class="grid-2">${field({ label: 'Status', name: 'status', type: 'select', value: i?.status || 'open', options: Object.entries(ST).map(([value, [label]]) => ({ value, label })) })}
        ${field({ label: 'Due date', name: 'due_date', type: 'date', value: i?.due_date || '' })}</div><div data-error></div></form>
      ${i ? html`<section><p class="field-label mb-4">Notes</p>${timeline(i.notes.map((n) => ({ title: n.author || '—', meta: formatDateTime(n.created_at), text: n.body, icon: 'message-square' })), { empty: 'No notes yet.' })}
        <form class="stack-sm mt-4" novalidate data-n>${field({ label: 'Add a note', name: 'body', type: 'textarea', attrs: 'rows="2"' })}<div>${btn('Add note', { type: 'submit', size: 'sm' })}</div></form></section>` : ''}</div>`,
      footer: canEdit ? html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Save', { type: 'submit', icon: 'save', attrs: 'form="st-form"' })}` : '' })
    const f = $('#st-form', d.body)
    f.addEventListener('submit', (e) => {
      e.preventDefault()
      const v = formData(f)
      if (!v.title) return setFieldErrors(f, { title: 'Enter a title' })
      const details = Object.fromEntries(k.fields.map(([fld]) => [fld, v[`d_${fld}`] || '']).filter(([, x]) => x))
      const body = { title: v.title, description: v.description || '', status: v.status, due_date: v.due_date || null, details }
      withBusy($('button[type=submit]', d.el), async () => {
        try { i ? await api.patch(`/strategic/items/${i.id}`, body) : await api.post('/strategic/items', { kind, ...body }); d.close(); toast.success('Saved'); load() } catch (err) { render($('[data-error]', f), alertBox('error', 'Not saved', err.message)) }
      })
    })
    $('[data-n]', d.body)?.addEventListener('submit', (e) => {
      e.preventDefault()
      const body = formData(e.currentTarget).body
      if (!body) return setFieldErrors(e.currentTarget, { body: 'Write a note' })
      withBusy($('button[type=submit]', e.currentTarget), async () => { try { await api.post(`/strategic/items/${i.id}/notes`, { body }); d.close(); toast.success('Note added'); load() } catch (err) { toast.error('Not added', err.message) } })
    })
  }
  $('[data-new]', panel)?.addEventListener('click', () => form(null))
  on(root, 'click', '[data-open]', (e, b) => form(rows.find((x) => String(x.id) === b.dataset.open)))
  load()
}
