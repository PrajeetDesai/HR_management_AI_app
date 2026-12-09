/** Claims: reimbursements with bill OCR (3.6) and travel TA/DA (3.9). */
import { api, download, upload } from '../../api.js'
import { auth } from '../../auth.js'
import { $, formData, html, on, render } from '../../dom.js'
import { formatDate, titleCase } from '../../format.js'
import { alertBox, btn, confirmDialog, emptyState, field, filePicker, ico, openDrawer, setFieldErrors, skeletonRows, tabs, toast, withBusy } from '../../ui.js'
import { heading, inr, isoDate, statusChip } from './common.js'

export async function claimsPage(main) {
  const me = auth.user.employee_id
  render(main, html`${heading('Claims', 'Reimbursements and travel claims. Approved claims are paid with the next salary.',
    me ? html`${btn('Travel claim', { variant: 'outline', icon: 'plane', attrs: 'data-travel' })}${btn('Reimbursement', { icon: 'receipt', attrs: 'data-reimb' })}` : '',
    '#/attendance-payroll/claims')}<div data-tabs></div>`)
  const items = [me && { id: 'mine', label: 'My claims', icon: 'user' }, auth.user.role !== 'employee' && { id: 'team', label: auth.user.role === 'manager' ? 'Team claims' : 'All claims', icon: 'users' },
    { id: 'policy', label: 'Policy', icon: 'scale' }].filter(Boolean)
  const t = tabs($('[data-tabs]', main), { tabs: items, onChange: (id, panel) => (id === 'policy' ? policy(panel) : list(panel, id === 'mine')) })
  $('[data-reimb]', main)?.addEventListener('click', () => reimbursementForm(() => t.select('mine')))
  $('[data-travel]', main)?.addEventListener('click', () => travelForm(() => t.select('mine')))
}

async function list(panel, mine) {
  render(panel, skeletonRows(3))
  let rows
  try { rows = await api.get('/claims', { mine }) } catch (err) { return render(panel, alertBox('error', err.message)) }
  render(panel, html`<div data-root>${rows.length ? html`<div class="stack">${rows.map((c) => html`<article class="card card-pad">
      <div class="offer-head"><div class="min-w-0"><p class="bold">${ico(c.kind === 'travel' ? 'plane' : 'receipt')} ${c.kind === 'travel' ? `Travel: ${c.travel?.destination || ''}` : titleCase(c.category)}
          ${mine ? '' : html`<span class="muted"> · ${c.employee.full_name}</span>`}</p>
        <p class="muted text-xs">${formatDate(c.bill_date)} · claimed ${inr(c.amount_claimed)} · eligible ${inr(c.amount_eligible)}${c.amount_approved != null ? ` · approved ${inr(c.amount_approved)}` : ''}</p></div>
        ${statusChip(c.status)}</div>
      ${(c.calculation.notes || []).length ? html`<ul class="reasons mt-2">${c.calculation.notes.map((n) => html`<li>${n}</li>`)}</ul>` : ''}
      ${c.kind === 'travel' && c.calculation.ta != null ? html`<p class="text-xs mt-2">TA ${inr(c.calculation.ta)} · DA ${inr(c.calculation.da)} · Lodging ${inr(c.calculation.lodging)} · ${c.calculation.days} day(s)</p>` : ''}
      ${c.ocr?.amount != null ? html`<p class="text-xs mt-2 muted">${ico('scan-text')} Bill read: ${inr(c.ocr.amount)}${c.ocr.date ? ` on ${formatDate(c.ocr.date)}` : ''}</p>` : ''}
      <div class="toolbar mt-2">${c.has_bill ? btn('Bill', { variant: 'ghost', size: 'sm', icon: 'download', attrs: html`data-bill="${c.id}" data-name="${c.bill_name}"` }) : ''}
        ${c.approval_request_id && auth.can('approvals') ? html`<a class="btn btn-ghost btn-sm" href="#/approvals/${c.approval_request_id}">Approval</a>` : ''}
        ${mine && c.status === 'pending' ? btn('Withdraw', { variant: 'ghost', size: 'sm', attrs: `data-cancel="${c.id}"` }) : ''}</div></article>`)}</div>`
    : html`<div class="card">${emptyState({ icon: 'receipt', title: 'No claims yet', description: mine ? 'Submit a reimbursement with the bill, or a travel claim.' : 'Claims from your team appear here.', compact: true })}</div>`}</div>`)
  const root = $('[data-root]', panel)
  on(root, 'click', '[data-bill]', (e, b) => download(`/claims/${b.dataset.bill}/bill`, b.dataset.name).catch((err) => toast.error('Download failed', err.message)))
  on(root, 'click', '[data-cancel]', async (e, b) => {
    if (!(await confirmDialog({ title: 'Withdraw this claim?', description: 'The approval request is cancelled.', confirmLabel: 'Withdraw', danger: true }))) return
    try { await api.post(`/claims/${b.dataset.cancel}/cancel`, {}); toast.success('Claim withdrawn'); list(panel, mine) } catch (err) { toast.error('Not withdrawn', err.message) }
  })
}

function reimbursementForm(done) {
  const d = openDrawer({ title: 'Reimbursement', description: 'Attach the bill: its amount and date are read automatically and checked against the monthly limit.',
    body: html`<form id="reimb-form" class="stack" novalidate><div data-picker></div><div data-scan aria-live="polite"></div>
      <div class="grid-2">${field({ label: 'Category', name: 'category', type: 'select', options: ['medical', 'internet', 'fuel', 'meals', 'other'].map((c) => ({ value: c, label: titleCase(c) })) })}
        ${field({ label: 'Amount (₹)', name: 'amount', type: 'number', required: true, attrs: 'min="1" step="0.01"' })}
        ${field({ label: 'Bill date', name: 'bill_date', type: 'date', required: true, value: isoDate(new Date()) })}</div>
      ${field({ label: 'Description', name: 'description', type: 'textarea', attrs: 'rows="2"' })}<div data-error></div></form>`,
    footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Submit claim', { type: 'submit', icon: 'send', attrs: 'form="reimb-form"' })}` })
  const form = $('#reimb-form', d.body)
  const picker = filePicker($('[data-picker]', form), { accept: ['pdf', 'png', 'jpg', 'jpeg'], label: 'Choose the bill' })
  $('input[type=file]', form).addEventListener('change', async () => {
    await new Promise((r) => setTimeout(r, 0))
    const f = picker.files()[0]
    if (!f) return
    const fd = new FormData()
    fd.append('file', f)
    try {
      const s = await upload('/claims/scan', fd)
      if (s.amount != null && !form.elements.amount.value) form.elements.amount.value = s.amount
      if (s.date) form.elements.bill_date.value = s.date
      render($('[data-scan]', form), s.amount != null || s.date ? alertBox('info', 'Read from the bill', `${s.amount != null ? `Amount ${inr(s.amount)}` : ''}${s.date ? ` · date ${formatDate(s.date)}` : ''}. Check before submitting.`)
        : alertBox('warning', 'Bill not read', s.note || 'Enter the amount and date yourself.'))
    } catch (err) { render($('[data-scan]', form), alertBox('warning', 'Bill not read', err.message)) }
  })
  form.addEventListener('submit', (e) => {
    e.preventDefault()
    const v = formData(form)
    const f = picker.files()[0]
    if (!f) return render($('[data-error]', form), alertBox('error', 'Attach the bill'))
    if (!(Number(v.amount) > 0)) return setFieldErrors(form, { amount: 'Enter the amount' })
    const fd = new FormData()
    for (const k of ['category', 'amount', 'bill_date', 'description']) fd.append(k, v[k] || '')
    fd.append('file', f)
    withBusy($('button[type=submit]', d.el), async () => {
      try {
        const c = await upload('/claims/reimbursement', fd)
        d.close()
        toast[c.calculation.flags?.length ? 'warning' : 'success']('Claim submitted', c.amount_eligible < c.amount_claimed ? `Eligible ${inr(c.amount_eligible)} under the policy limit.` : 'Sent for approval.')
        done()
      } catch (err) { render($('[data-error]', form), alertBox('error', 'Not submitted', err.message)) }
    })
  })
}

function travelForm(done) {
  const y = isoDate(new Date(Date.now() - 864e5))
  const d = openDrawer({ title: 'Travel claim', description: 'TA and DA are calculated from the travel policy.', body: html`<form id="travel-form" class="stack" novalidate>
    ${field({ label: 'Destination', name: 'destination', required: true })}
    <div class="grid-2">${field({ label: 'From', name: 'from_date', type: 'date', value: y, required: true })}${field({ label: 'To', name: 'to_date', type: 'date', value: y, required: true })}
      ${field({ label: 'City tier', name: 'city_tier', type: 'select', options: [{ value: 'A', label: 'A (metro)' }, { value: 'B', label: 'B' }, { value: 'C', label: 'C' }] })}
      ${field({ label: 'Mode', name: 'mode', type: 'select', options: [['train', 'Train'], ['bus', 'Bus'], ['air', 'Air'], ['taxi', 'Taxi'], ['own_car', 'Own car'], ['own_bike', 'Own bike']].map(([value, label]) => ({ value, label })) })}
      ${field({ label: 'Distance (km, own vehicle)', name: 'distance_km', type: 'number', attrs: 'min="0"' })}${field({ label: 'Fare (₹)', name: 'fare', type: 'number', attrs: 'min="0"' })}
      ${field({ label: 'Lodging (₹)', name: 'lodging', type: 'number', attrs: 'min="0"' })}</div>
    <div data-calc aria-live="polite"></div><div data-picker></div>${field({ label: 'Purpose', name: 'description', type: 'textarea', attrs: 'rows="2"' })}<div data-error></div></form>`,
    footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Submit claim', { type: 'submit', icon: 'send', attrs: 'form="travel-form"' })}` })
  const form = $('#travel-form', d.body)
  const picker = filePicker($('[data-picker]', form), { accept: ['pdf', 'png', 'jpg', 'jpeg'], label: 'Tickets / bills (optional)' })
  const body = () => { const v = formData(form); return { destination: v.destination || 'Trip', from_date: v.from_date, to_date: v.to_date, city_tier: v.city_tier, mode: v.mode,
    distance_km: v.distance_km ? Number(v.distance_km) : null, fare: v.fare ? Number(v.fare) : null, lodging: v.lodging ? Number(v.lodging) : null } }
  const calc = async () => {
    try {
      const c = await api.post('/claims/travel/preview', body())
      render($('[data-calc]', form), alertBox('info', `Eligible ${inr(c.eligible)}`, html`TA ${inr(c.ta)} · DA ${inr(c.da)} (${c.days} day${c.days === 1 ? '' : 's'}) · Lodging ${inr(c.lodging)}
        ${c.notes.length ? html`<ul class="reasons mt-2">${c.notes.map((n) => html`<li>${n}</li>`)}</ul>` : ''}`))
    } catch (err) { render($('[data-calc]', form), alertBox('warning', err.message)) }
  }
  form.addEventListener('change', calc)
  form.addEventListener('submit', (e) => {
    e.preventDefault()
    const b = body()
    if (!formData(form).destination) return setFieldErrors(form, { destination: 'Where did you travel?' })
    const fd = new FormData()
    for (const [k, v] of Object.entries(b)) if (v != null) fd.append(k, v)
    fd.append('description', formData(form).description || '')
    if (picker.files()[0]) fd.append('file', picker.files()[0])
    withBusy($('button[type=submit]', d.el), async () => {
      try { await upload('/claims/travel', fd); d.close(); toast.success('Travel claim submitted', 'Sent for approval.'); done() } catch (err) { render($('[data-error]', form), alertBox('error', 'Not submitted', err.message)) }
    })
  })
}

async function policy(panel) {
  const p = await api.get('/claims/policy')
  const t = p.travel
  render(panel, html`<div class="grid-2"><section class="card"><div class="card-header"><h2 class="card-title">Monthly reimbursement limits</h2></div><div class="card-body"><ul class="list-divided">
      ${Object.entries(p.reimbursement_limits).map(([k, v]) => html`<li class="list-row justify-between"><span>${titleCase(k)}</span><strong>${inr(v)}</strong></li>`)}</ul>
      <p class="muted text-xs mt-2">Bills older than ${p.max_bill_age_days} days are flagged.</p></div></section>
    <section class="card"><div class="card-header"><h2 class="card-title">Travel (TA/DA)</h2></div><div class="card-body"><ul class="list-divided">
      ${['A', 'B', 'C'].map((c) => html`<li class="list-row justify-between"><span>Tier ${c}: DA / lodging per night</span><strong>${inr(t.da_per_day[c])} / ${inr(t.lodging_per_night[c])}</strong></li>`)}
      ${Object.entries(t.km_rate).map(([k, v]) => html`<li class="list-row justify-between"><span>${titleCase(k)} per km</span><strong>${inr(v)}</strong></li>`)}
      <li class="list-row justify-between"><span>Same-day trip DA</span><strong>${t.same_day_da_percent}%</strong></li></ul></div></section></div>`)
}
