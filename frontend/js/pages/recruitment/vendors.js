/** Vendor coordination: agencies, their contacts, candidates they submitted, and a running notes log. */
import { api } from '../../api.js'
import { $, formData, html, on, render } from '../../dom.js'
import { formatDate, formatDateTime } from '../../format.js'
import {
  alertBox, badge, btn, confirmDialog, descriptionList, emptyState, field, ico, openDrawer, setFieldErrors, skeletonRows, tabs, timeline, toast, withBusy,
} from '../../ui.js'
import { R, can, clearLookups, heading, stageBadge, years } from './common.js'

export async function vendorsPage(main) {
  render(main, html`${heading('Recruitment vendors', 'Agencies you work with, their contacts, the candidates they submitted and your notes.',
    can('create') ? html`${btn('Add vendor', { icon: 'plus', attrs: 'data-add' })}` : '', '#/recruitment/vendors')}
    <div class="toolbar mb-4"><label class="check-inline text-sm"><input type="checkbox" class="checkbox" data-inactive> Show inactive vendors</label></div>
    <div data-list>${skeletonRows(3, 'sk-block')}</div>`)
  const list = $('[data-list]', main)
  let vendors = []
  const draw = () => {
    const shown = $('[data-inactive]', main).checked ? vendors : vendors.filter((v) => v.is_active)
    render(list, shown.length ? html`<div class="grid-3 stagger">${shown.map((v) => html`<button type="button" class="card card-interactive vendor-card" data-open="${v.id}">
        <div class="flex items-center justify-between gap-2 w-full"><span class="flex items-center gap-2 min-w-0"><span class="icon-tile tone-info">${ico('building-2')}</span>
          <span class="bold truncate">${v.name}</span></span>${v.is_active ? badge('Active', 'success', { dot: true }) : badge('Inactive', 'secondary', { dot: true })}</div>
        <span class="muted text-sm">${v.email || 'No email'}${v.phone ? ` · ${v.phone}` : ''}</span>
        <span class="vendor-stats"><span><strong>${v.candidate_count}</strong><span class="muted">submitted</span></span>
          <span><strong>${v.hired_count}</strong><span class="muted">joined</span></span>
          <span><strong>${v.fee_percent != null ? `${v.fee_percent}%` : '—'}</strong><span class="muted">fee</span></span></span></button>`)}</div>`
      : emptyState({ icon: 'building-2', title: 'No vendors yet', description: 'Add the recruitment agencies you work with to track their submissions.',
        action: can('create') ? btn('Add vendor', { icon: 'plus', attrs: 'data-add' }) : '' }))
  }
  const load = async () => {
    try { vendors = await api.get(`${R}/vendors`); draw() } catch (err) { render(list, alertBox('error', 'Vendors unavailable', err.message)) }
  }
  $('[data-inactive]', main).addEventListener('change', draw)
  on(main, 'click', '[data-add]', () => vendorForm(null, () => { clearLookups(); load() }))
  on(list, 'click', '[data-open]', (e, b) => vendorDrawer(Number(b.dataset.open), () => { clearLookups(); load() }))
  await load()
}

function vendorFormFields(v) {
  return html`${field({ label: 'Agency name', name: 'name', value: v?.name, required: true, attrs: 'maxlength="150"' })}
    <div class="grid-2">${field({ label: 'Email', name: 'email', type: 'email', value: v?.email })}${field({ label: 'Phone', name: 'phone', type: 'tel', value: v?.phone })}
      ${field({ label: 'Website', name: 'website', value: v?.website, placeholder: 'https://', attrs: 'maxlength="200"' })}
      ${field({ label: 'Placement fee (% of CTC)', name: 'fee_percent', type: 'number', value: v?.fee_percent ?? '', attrs: 'min="0" max="100" step="0.5"' })}</div>
    ${field({ label: 'Agreement & specialisation', name: 'notes', type: 'textarea', value: v?.notes, placeholder: 'e.g. IT roles in Pune; 90-day replacement guarantee', attrs: 'rows="4"' })}
    <label class="check-inline"><input type="checkbox" class="checkbox" name="is_active" ${!v || v.is_active ? 'checked' : ''}> Active vendor</label>`
}

function readVendor(form) {
  const v = formData(form)
  return { name: v.name, email: v.email || null, phone: v.phone || null, website: v.website || null,
    fee_percent: v.fee_percent === '' ? null : Number(v.fee_percent), notes: v.notes || '', is_active: form.elements.is_active.checked }
}

function vendorForm(vendor, done) {
  const d = openDrawer({ title: 'Add vendor', body: html`<form id="vendor-form" class="stack" novalidate>${vendorFormFields(vendor)}<div data-error></div></form>`,
    footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Add vendor', { type: 'submit', icon: 'save', attrs: 'form="vendor-form"' })}` })
  const form = $('#vendor-form', d.body)
  form.addEventListener('submit', (e) => {
    e.preventDefault()
    const payload = readVendor(form)
    if (!payload.name) return setFieldErrors(form, { name: 'Enter the agency name' })
    withBusy($('button[type=submit]', d.el), async () => {
      try { const saved = await api.post(`${R}/vendors`, payload); d.close(); toast.success('Vendor added', saved.name); done?.(saved) } catch (err) {
        setFieldErrors(form, err.fields)
        render($('[data-error]', form), alertBox('error', 'Could not save', err.message))
      }
    })
  })
}

async function vendorDrawer(id, onChange) {
  const d = openDrawer({ title: 'Vendor', body: skeletonRows(6) })
  let v
  const load = async () => { v = await api.get(`${R}/vendors/${id}`); $('.overlay-title', d.el).textContent = v.name }
  try { await load() } catch (err) { render(d.body, alertBox('error', 'Vendor unavailable', err.message)); return }
  render(d.body, html`<div data-vtabs></div>`)

  const details = (panel) => {
    if (!can('update')) {
      render(panel, html`<div class="mt-4">${descriptionList([['Email', v.email], ['Phone', v.phone], ['Website', v.website], ['Fee', v.fee_percent != null ? `${v.fee_percent}%` : null],
        ['Status', v.is_active ? 'Active' : 'Inactive'], ['Since', formatDate(v.created_at)]])}</div>
        ${v.notes ? html`<p class="pre mt-4">${v.notes}</p>` : ''}`)
      return
    }
    render(panel, html`<form class="stack mt-4" novalidate data-vform>${vendorFormFields(v)}<div data-error></div>
      <div class="toolbar">${btn('Save changes', { type: 'submit', icon: 'save' })}${can('delete') ? btn('Delete vendor', { variant: 'ghost', icon: 'trash-2', attrs: 'data-del' }) : ''}</div></form>`)
    const form = $('[data-vform]', panel)
    form.addEventListener('submit', (e) => {
      e.preventDefault()
      const payload = readVendor(form)
      if (!payload.name) return setFieldErrors(form, { name: 'Enter the agency name' })
      withBusy($('button[type=submit]', form), async () => {
        try { await api.patch(`${R}/vendors/${id}`, payload); await load(); toast.success('Vendor updated'); onChange?.() } catch (err) {
          setFieldErrors(form, err.fields)
          render($('[data-error]', form), alertBox('error', 'Could not save', err.message))
        }
      })
    })
    $('[data-del]', form)?.addEventListener('click', async () => {
      if (!(await confirmDialog({ title: `Delete ${v.name}?`, description: 'Their contacts and notes are deleted. Candidates they submitted are kept.', confirmLabel: 'Delete vendor', danger: true }))) return
      try { await api.delete(`${R}/vendors/${id}`); d.close(); toast.success('Vendor deleted'); onChange?.() } catch (err) { toast.error('Could not delete', err.message) }
    })
  }

  const contacts = (panel) => {
    render(panel, html`<div data-croot class="stack mt-4">
      ${v.contacts.length ? html`<ul class="list-divided">${v.contacts.map((c) => html`<li class="list-row"><span class="icon-tile tone-primary">${ico('user')}</span>
        <div class="flex-1 min-w-0"><p class="bold">${c.name}${c.title ? html` <span class="muted text-xs">· ${c.title}</span>` : ''}</p>
          <p class="muted text-xs">${[c.email, c.phone].filter(Boolean).join(' · ') || 'No contact details'}</p></div>
        ${can('update') ? btn(`Remove ${c.name}`, { variant: 'ghost', size: 'sm', icon: 'trash-2', iconOnly: true, attrs: html`data-del-contact="${c.id}"` }) : ''}</li>`)}</ul>`
        : html`<p class="muted text-sm">No contacts yet.</p>`}
      ${can('update') ? html`<form class="card card-pad stack-sm" novalidate data-cform><h3 class="card-title">Add contact</h3>
        <div class="grid-2">${field({ label: 'Name', name: 'name', required: true, attrs: 'maxlength="120"' })}${field({ label: 'Role', name: 'title', placeholder: 'e.g. Account manager', attrs: 'maxlength="100"' })}
          ${field({ label: 'Email', name: 'email', type: 'email' })}${field({ label: 'Phone', name: 'phone', type: 'tel' })}</div>
        <div>${btn('Add contact', { type: 'submit', size: 'sm', icon: 'plus' })}</div></form>` : ''}</div>`)
    const root = $('[data-croot]', panel)
    $('[data-cform]', root)?.addEventListener('submit', (e) => {
      e.preventDefault()
      const form = e.currentTarget
      const x = formData(form)
      if (!x.name) return setFieldErrors(form, { name: 'Enter the contact\'s name' })
      withBusy($('button[type=submit]', form), async () => {
        try { await api.post(`${R}/vendors/${id}/contacts`, { name: x.name, title: x.title || null, email: x.email || null, phone: x.phone || null }); await load(); toast.success('Contact added'); contacts(panel) } catch (err) {
          setFieldErrors(form, err.fields)
          if (!Object.keys(err.fields || {}).length) toast.error('Could not add', err.message)
        }
      })
    })
    on(root, 'click', '[data-del-contact]', async (e, b) => {
      if (!(await confirmDialog({ title: 'Remove this contact?', description: 'The contact is removed from this vendor.', confirmLabel: 'Remove', danger: true }))) return
      try { await api.delete(`${R}/vendor-contacts/${b.dataset.delContact}`); await load(); contacts(panel) } catch (err) { toast.error('Could not remove', err.message) }
    })
  }

  const candidates = async (panel) => {
    render(panel, html`<div class="mt-4" data-cands>${skeletonRows(3)}</div>`)
    const box = $('[data-cands]', panel)
    try {
      const rows = await api.get(`${R}/vendors/${id}/candidates`)
      render(box, rows.length ? html`<ul class="list-divided">${rows.map(({ candidate: c, stages }) => html`<li class="list-row items-start">
        <div class="flex-1 min-w-0"><a class="bold" href="#/recruitment/candidates/${c.id}">${c.full_name}</a>
          <p class="muted text-xs">${c.current_title || 'Title not stated'} · ${years(c.total_experience)} · submitted ${formatDate(c.created_at)}</p></div>
        <span class="stage-chips">${stages.length ? stages.map((s) => stageBadge(s)) : badge('Not in a job', 'outline')}</span></li>`)}</ul>`
        : emptyState({ icon: 'users', title: 'No candidates yet', description: 'Pick this vendor when you upload resumes or import a file to track their submissions.', compact: true }))
    } catch (err) { render(box, alertBox('error', 'Candidates unavailable', err.message)) }
  }

  const notes = (panel) => {
    render(panel, html`<div class="stack mt-4" data-nroot>
      ${can('create') ? html`<form class="stack-sm" novalidate data-nform>${field({ label: 'Add a note', name: 'body', type: 'textarea', placeholder: 'Call summary, agreement change, follow-up…', attrs: 'rows="3" maxlength="5000"' })}
        <div>${btn('Add note', { type: 'submit', size: 'sm', icon: 'message-square' })}</div></form>` : ''}
      ${timeline(v.note_log.map((n) => ({ title: n.author?.full_name || 'Former user', meta: formatDateTime(n.created_at), text: n.body, icon: 'message-square', tone: 'info' })), { empty: 'No notes yet.' })}</div>`)
    $('[data-nform]', panel)?.addEventListener('submit', (e) => {
      e.preventDefault()
      const form = e.currentTarget
      const body = formData(form).body
      if (!body) return setFieldErrors(form, { body: 'Write a note' })
      withBusy($('button[type=submit]', form), async () => {
        try { await api.post(`${R}/vendors/${id}/notes`, { body }); await load(); toast.success('Note added'); notes(panel) } catch (err) { toast.error('Could not add the note', err.message) }
      })
    })
  }

  const renderers = { details, contacts, candidates, notes }
  tabs($('[data-vtabs]', d.body), {
    tabs: [{ id: 'details', label: 'Details' }, { id: 'contacts', label: 'Contacts', count: v.contacts.length }, { id: 'candidates', label: 'Candidates', count: v.candidate_count },
      { id: 'notes', label: 'Notes', count: v.note_log.length }],
    onChange: (tabId, panel) => renderers[tabId](panel),
  })
}

