/** Labour law tracking (7.6): law and rate changes with effective dates. */
import { api } from '../../api.js'
import { $, formData, html, on, render } from '../../dom.js'
import { formatDate } from '../../format.js'
import { alertBox, badge, btn, emptyState, field, ico, openDrawer, setFieldErrors, skeletonRows, toast, withBusy } from '../../ui.js'
import { X, can, heading } from './common.js'

const CATS = { pf: 'PF', esic: 'ESIC', pt: 'Professional tax', gratuity: 'Gratuity', minimum_wages: 'Minimum wages', bonus: 'Bonus', leave: 'Leave', safety: 'Safety', other: 'Other' }

export async function labourLawsPage(main) {
  const edit = can('update')
  render(main, html`${heading('Labour law updates', 'Law and rate changes with effective dates. Payroll rates themselves are changed in Statutory settings.',
    edit ? btn('Add update', { icon: 'plus', attrs: 'data-new' }) : '', '#/compliance-exit/labour-laws')}
    <div class="toolbar mb-4"><label class="sr-only" for="ll-cat">Category</label><select class="select" id="ll-cat" data-cat><option value="">All categories</option>${Object.entries(CATS).map(([v, l]) => html`<option value="${v}">${l}</option>`)}</select></div>
    <div data-root>${skeletonRows(3)}</div>`)
  const root = $('[data-root]', main)
  let rows = []
  const load = async () => {
    try { rows = await api.get(`${X}/labour-laws`, { category: $('[data-cat]', main).value }) } catch (err) { return render(root, alertBox('error', err.message)) }
    render(root, rows.length ? html`<div class="card"><ul class="list-divided">${rows.map((x) => html`<li class="list-row wrap items-start"><span class="icon-tile tone-info">${ico('scroll-text')}</span><div class="flex-1 min-w-0"><p class="bold">${x.title}</p>
        <p class="muted text-xs">${CATS[x.category]} · ${x.jurisdiction} · effective ${formatDate(x.effective_from)}</p>
        ${x.old_rate || x.new_rate ? html`<p class="text-sm">${x.old_rate || '—'} → <strong>${x.new_rate || '—'}</strong></p>` : ''}${x.summary ? html`<p class="text-sm">${x.summary}</p>` : ''}
        ${x.action ? html`<p class="text-sm">${ico(x.action_done ? 'circle-check' : 'circle-alert')} ${x.action}</p>` : ''}
        ${x.reference_url ? html`<a class="text-sm" href="${x.reference_url}" target="_blank" rel="noopener noreferrer">Reference ${ico('external-link')}</a>` : ''}</div>
        ${badge(x.in_effect ? 'In effect' : 'Upcoming', x.in_effect ? 'success' : 'info', { dot: true })}${x.action && !x.action_done ? badge('Action needed', 'warning') : ''}
        ${edit ? btn(`Edit ${x.title}`, { variant: 'ghost', size: 'sm', icon: 'pencil', iconOnly: true, attrs: `data-edit="${x.id}"` }) : ''}</li>`)}</ul></div>`
      : html`<div class="card">${emptyState({ icon: 'scroll-text', title: 'No updates', description: 'Record a change in law or rates to track what HR must do.', compact: true })}</div>`)
  }
  const form = (x) => {
    const d = openDrawer({ title: x ? 'Edit update' : 'Add update', body: html`<form id="ll-form" class="stack" novalidate>${field({ label: 'Title', name: 'title', value: x?.title, required: true })}
      <div class="grid-2">${field({ label: 'Category', name: 'category', type: 'select', value: x?.category || 'pf', options: Object.entries(CATS).map(([value, label]) => ({ value, label })) })}${field({ label: 'Central or state', name: 'jurisdiction', value: x?.jurisdiction || 'Central' })}
        ${field({ label: 'Old rate or rule', name: 'old_rate', value: x?.old_rate })}${field({ label: 'New rate or rule', name: 'new_rate', value: x?.new_rate })}</div>
      ${field({ label: 'Effective from', name: 'effective_from', type: 'date', value: x?.effective_from, required: true })}${field({ label: 'Summary', name: 'summary', type: 'textarea', value: x?.summary, attrs: 'rows="2"' })}
      ${field({ label: 'Action for HR', name: 'action', type: 'textarea', value: x?.action, attrs: 'rows="2"' })}${field({ label: 'Reference link', name: 'reference_url', type: 'url', value: x?.reference_url, placeholder: 'https://' })}
      <label class="check-inline"><input type="checkbox" class="checkbox" name="action_done" ${x?.action_done ? 'checked' : ''}> Action done</label><div data-error></div></form>`,
      footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Save', { type: 'submit', icon: 'save', attrs: 'form="ll-form"' })}` })
    const f = $('#ll-form', d.body)
    f.addEventListener('submit', (e) => {
      e.preventDefault()
      const v = formData(f)
      if (!v.title || !v.effective_from) return setFieldErrors(f, { title: v.title ? '' : 'Enter a title', effective_from: v.effective_from ? '' : 'Choose the date' })
      const body = { ...Object.fromEntries(['title', 'category', 'jurisdiction', 'old_rate', 'new_rate', 'effective_from', 'summary', 'action', 'reference_url'].map((k) => [k, v[k] || ''])), action_done: f.elements.action_done.checked }
      withBusy($('button[type=submit]', d.el), async () => {
        try { x ? await api.put(`${X}/labour-laws/${x.id}`, body) : await api.post(`${X}/labour-laws`, body); d.close(); toast.success('Update saved'); load() } catch (err) { render($('[data-error]', f), alertBox('error', 'Not saved', err.message)) }
      })
    })
  }
  $('[data-new]', main)?.addEventListener('click', () => form(null))
  $('[data-cat]', main).addEventListener('change', load)
  on(root, 'click', '[data-edit]', (e, b) => form(rows.find((x) => String(x.id) === b.dataset.edit)))
  load()
}
