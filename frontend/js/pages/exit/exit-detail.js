/** One exit: timeline, clearance, knowledge transfer, exit interview, settlement and letters. */
import { api, download, upload } from '../../api.js'
import { auth } from '../../auth.js'
import { $, $$, formData, html, on, render } from '../../dom.js'
import { formatCurrency, formatDate, formatDateTime } from '../../format.js'
import { alertBox, badge, btn, checkboxGroup, checkedValues, confirmDialog, descriptionList, emptyState, field, ico, openDrawer, openModal, setFieldErrors,
  skeletonRows, stepper, stepsFromIndex, tabs, timeline, toast, withBusy } from '../../ui.js'
import { DEPT, X, clearanceStatus, exitStatus, fnfStatus, heading, ktStatus, meta } from './common.js'
import { choosePerson } from '../people.js'
import { clearanceDrawer } from './exits.js'

export async function exitDetailPage(main, params) {
  render(main, html`${heading('Exit', '')}<div data-root>${skeletonRows(5)}</div>`)
  const root = $('[data-root]', main)
  let c
  let active
  const load = async (tab) => {
    active = tab || active
    try { c = await api.get(`${X}/cases/${params.id}`) } catch (err) { return render(root, alertBox('error', err.message)) }
    if (root.isConnected) draw()
  }
  const step = () => (c.status === 'pending' ? 0 : c.status === 'completed' ? (c.settlement?.paid_on ? 5 : 4) : c.clearance_done < c.clearance_total ? 1 : c.settlement_status === 'pending' ? 3 : 2)
  const draw = () => {
    render(root, html`<a class="back-link" href="#/compliance-exit/exits">${ico('arrow-left')}All exits</a>
      <section class="card mt-2"><div class="card-header"><div><h2 class="card-title">${c.employee.full_name} <span class="mono muted">${c.employee.employee_code}</span></h2>
          <p class="card-desc">${c.kind_label}${c.designation ? ` · ${c.designation}` : ''}${c.employee.department ? ` · ${c.employee.department}` : ''}</p></div>
        <span class="toolbar">${exitStatus(c.status)}${c.can.manage && c.status === 'notice' ? btn('Change last day', { variant: 'outline', size: 'sm', icon: 'calendar-days', attrs: 'data-lwd' }) : ''}
          ${c.can.withdraw ? btn(c.is_own ? 'Withdraw resignation' : 'Cancel exit', { variant: 'outline', size: 'sm', icon: 'undo-2', attrs: 'data-withdraw' }) : ''}</span></div>
      <div class="card-body stack">${['pending', 'notice', 'completed'].includes(c.status) ? stepper(stepsFromIndex(['Approval', 'Clearance', 'Settlement', 'Settlement approval', 'Exited'], step()), { horizontal: true }) : ''}
        ${c.direct_reports && c.status !== 'withdrawn' && c.status !== 'rejected' ? alertBox('warning', `${c.direct_reports} people report to this employee`, 'Assign them a new manager in Employees before the last working day.') : ''}
        ${descriptionList([['Resignation / notice date', formatDate(c.resignation_date)], ['Notice period', `${c.notice_days} days`], ['Last working day by policy', formatDate(c.policy_last_day)],
          ['Requested last day', c.requested_last_day ? formatDate(c.requested_last_day) : null], ['Last working day', formatDate(c.last_working_day)],
          ['Notice shortfall', c.days_short ? `${c.days_short} days${c.notice_waived ? ' (waived)' : ''}` : 'None']])}
        ${c.reason ? html`<div><p class="field-label">Reason given</p><p class="pre">${c.reason}</p></div>` : ''}</div></section>
      <div class="mt-4" data-tabs></div>`)
    const items = [{ id: 'timeline', label: 'Timeline', icon: 'history' }, c.clearances.length && { id: 'clearance', label: 'Clearance', icon: 'badge-check' },
      { id: 'kt', label: 'Knowledge transfer', icon: 'book-open-check' }, c.can.interview && ['notice', 'completed'].includes(c.status) && { id: 'interview', label: 'Exit interview', icon: 'message-square' },
      (c.can.manage || c.settlement) && ['notice', 'completed'].includes(c.status) && { id: 'settlement', label: 'Settlement', icon: 'hand-coins' },
      (c.can.manage || c.is_own) && c.status === 'completed' && { id: 'letters', label: 'Letters', icon: 'file-check' }].filter(Boolean)
    const views = { timeline: timelineTab, clearance: clearanceTab, kt: ktTab, interview: interviewTab, settlement: settlementTab, letters: lettersTab }
    tabs($('[data-tabs]', root), { tabs: items, active: items.some((i) => i.id === active) ? active : undefined, onChange: (id, panel) => { active = id; views[id](panel, c, load) } })
    $('[data-lwd]', root)?.addEventListener('click', () => lastDayForm(c, load))
    $('[data-withdraw]', root)?.addEventListener('click', async (e) => {
      const b = e.currentTarget
      const ok = await confirmDialog({ title: c.is_own ? 'Withdraw your resignation?' : 'Cancel this exit?', description: c.is_own ? 'Your manager will be told.' : 'The employee returns to active status.', confirmLabel: c.is_own ? 'Withdraw' : 'Cancel exit', danger: true })
      if (ok) withBusy(b, async () => { try { await api.post(`${X}/cases/${c.id}/withdraw`, {}); toast.success(c.is_own ? 'Resignation withdrawn' : 'Exit cancelled'); load('timeline') } catch (err) { toast.error('Not changed', err.message) } })
    })
  }
  load()
}

function lastDayForm(c, load) {
  const m = openModal({ title: 'Last working day', size: 'sm', body: html`<form class="stack" novalidate data-f>${field({ label: 'Last working day', name: 'last_working_day', type: 'date', value: c.last_working_day, required: true, hint: `By policy: ${formatDate(c.policy_last_day)}` })}
    <label class="check-inline"><input type="checkbox" class="checkbox" name="notice_waived" ${c.notice_waived ? 'checked' : ''}> Waive the notice shortfall (no recovery)</label>
    <label class="check-inline"><input type="checkbox" class="checkbox" name="gratuity_min_waived" ${c.gratuity_min_waived ? 'checked' : ''}> Waive the gratuity minimum service (death, disablement, fixed term)</label>
    ${field({ label: 'Note', name: 'note', type: 'textarea', attrs: 'rows="2"' })}</form>`,
    footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Save', { icon: 'save', attrs: 'data-go' })}` })
  $('[data-go]', m.el).addEventListener('click', (e) => withBusy(e.currentTarget, async () => {
    const f = $('[data-f]', m.el)
    const v = formData(f)
    if (!v.last_working_day) return setFieldErrors(f, { last_working_day: 'Choose a date' })
    try {
      await api.patch(`${X}/cases/${c.id}/last-day`, { last_working_day: v.last_working_day, notice_waived: f.elements.notice_waived.checked, gratuity_min_waived: f.elements.gratuity_min_waived.checked, note: v.note || '' })
      m.close(); toast.success('Last working day saved'); load()
    } catch (err) { setFieldErrors(f, { last_working_day: err.message }) }
  }))
}

function timelineTab(panel, c) {
  render(panel, html`<div class="card card-pad">${timeline(c.events.map((e) => ({ title: e.title, text: e.text, tone: e.tone, icon: e.icon, meta: `${formatDateTime(e.at)}${e.actor ? ` · ${e.actor}` : ''}` })))}
    ${c.status === 'pending' && c.approval_request_id && auth.can('approvals') ? html`<a class="btn btn-outline btn-sm mt-4" href="#/approvals/${c.approval_request_id}">Open approval</a>` : ''}</div>`)
}

function clearanceTab(panel, c, load) {
  render(panel, html`<div class="grid-2" data-root>${c.clearances.map((x) => html`<section class="card card-pad stack-sm"><div class="offer-head"><h3 class="card-title">${ico(DEPT[x.department][1])} ${DEPT[x.department][0]}</h3>${clearanceStatus(x.status)}</div>
    <ul class="checklist">${x.items.map((i) => html`<li class="${i.done ? 'done' : ''}">${ico(i.done ? 'circle-check' : 'circle-dashed')}<span>${i.text}</span><span class="sr-only">${i.done ? '(done)' : '(not done)'}</span></li>`)}</ul>
    <p class="muted text-xs">${x.cleared_by ? `Cleared by ${x.cleared_by}, ${formatDateTime(x.cleared_at)}` : `Assigned to ${x.assignee?.full_name || 'HR'}`}${x.recovery_amount ? ` · recovery ${formatCurrency(x.recovery_amount)}` : ''}</p>
    ${x.remarks ? html`<p class="text-sm">${x.remarks}</p>` : ''}
    ${x.can_edit && c.status === 'notice' ? html`<div>${btn(`Update ${DEPT[x.department][0]}`, { size: 'sm', variant: 'outline', icon: 'pencil', attrs: `data-cl="${x.id}"` })}</div>` : ''}</section>`)}</div>`)
  on($('[data-root]', panel), 'click', '[data-cl]', async (e, b) => {
    const x = c.clearances.find((i) => String(i.id) === b.dataset.cl)
    let people = null
    if (c.can.manage) {
      try { people = await choosePerson({ load: (search) => api.get(`${X}/assignees`, { search }), keep: [{ value: '', label: 'HR' }], current: x.assignee }) } catch { /* assignment stays hidden */ }
    }
    clearanceDrawer(x, c.employee.full_name, () => load('clearance'), { assignees: people })
  })
}

function ktTab(panel, c, load) {
  const open = c.can.kt && ['pending', 'notice'].includes(c.status)
  render(panel, html`<div data-root>${open ? html`<div class="toolbar mb-4">${btn('Add item', { icon: 'plus', attrs: 'data-new' })}</div>` : ''}
    ${c.kt_items.length ? html`<div class="card"><ul class="list-divided">${c.kt_items.map((k) => html`<li class="list-row wrap items-start"><div class="flex-1 min-w-0"><p class="bold">${k.title}</p>
      <p class="muted text-xs">${k.recipient ? `To ${k.recipient.full_name}` : 'No recipient yet'}${k.due_date ? ` · due ${formatDate(k.due_date)}` : ''}</p>${k.description ? html`<p class="text-sm">${k.description}</p>` : ''}
      ${c.can.kt ? k.documents.map((d) => btn(d.name, { variant: 'ghost', size: 'sm', icon: 'download', attrs: html`data-doc="${d.id}" data-name="${d.name}"` })) : ''}</div>${ktStatus(k.status)}
      ${open ? btn(`Edit ${k.title}`, { variant: 'ghost', size: 'sm', icon: 'pencil', iconOnly: true, attrs: `data-edit="${k.id}"` }) : ''}</li>`)}</ul></div>`
    : html`<div class="card">${emptyState({ icon: 'book-open-check', title: 'No handover items', description: 'List what must be handed over, to whom and by when, and attach documents.', compact: true })}</div>`}</div>`)
  const root = $('[data-root]', panel)
  const form = async (k) => {
    let who
    try {
      who = await choosePerson({ load: (search) => api.get(`${X}/kt/people`, { search }), keep: [{ value: '', label: 'Not decided' }], current: k?.recipient, skip: (p) => p.id === c.employee.id })
    } catch (err) { return toast.error('Not available', err.message) }
    const d = openDrawer({ title: k ? 'Edit handover item' : 'Add handover item', body: html`<form id="kt-form" class="stack" novalidate>${field({ label: 'Title', name: 'title', value: k?.title, required: true })}
      ${field({ label: 'Details', name: 'description', type: 'textarea', value: k?.description, attrs: 'rows="3"' })}
      ${field({ label: 'Hand over to', name: 'recipient_id', type: 'select', value: k?.recipient?.id || '', options: who.options })}
      <div class="grid-2">${field({ label: 'Due', name: 'due_date', type: 'date', value: k?.due_date || c.last_working_day })}${field({ label: 'Status', name: 'status', type: 'select', value: k?.status || 'pending', options: [{ value: 'pending', label: 'Pending' }, { value: 'in_progress', label: 'In progress' }, { value: 'done', label: 'Done' }] })}</div>
      ${k ? html`<div class="field"><label class="field-label" for="kt-file">Attach a document</label><input class="input" type="file" id="kt-file" name="file"></div>` : html`<p class="muted text-xs">Save the item, then edit it to attach documents.</p>`}<div data-error></div></form>`,
      footer: html`${k ? btn('Delete', { variant: 'ghost', icon: 'trash-2', attrs: 'data-del' }) : ''}${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Save', { type: 'submit', icon: 'save', attrs: 'form="kt-form"' })}` })
    const f = $('#kt-form', d.body)
    who.bind($('[name=recipient_id]', f))
    f.addEventListener('submit', (e) => {
      e.preventDefault()
      const v = formData(f)
      if (!v.title) return setFieldErrors(f, { title: 'Enter a title' })
      const body = { title: v.title, description: v.description || '', recipient_id: v.recipient_id ? Number(v.recipient_id) : null, due_date: v.due_date || null, status: v.status }
      withBusy($('button[type=submit]', d.el), async () => {
        try {
          const file = f.elements.file?.files[0]
          if (file) { const fd = new FormData(); fd.append('file', file); await upload(`${X}/kt/${k.id}/documents`, fd) }
          k ? await api.put(`${X}/kt/${k.id}`, body) : await api.post(`${X}/cases/${c.id}/kt`, body)
          d.close(); toast.success('Handover saved'); load('kt')
        } catch (err) { render($('[data-error]', f), alertBox('error', 'Not saved', err.message)) }
      })
    })
    $('[data-del]', d.el)?.addEventListener('click', (e) => withBusy(e.currentTarget, async () => { try { await api.delete(`${X}/kt/${k.id}`); d.close(); toast.success('Item deleted'); load('kt') } catch (err) { toast.error('Not deleted', err.message) } }))
  }
  $('[data-new]', root)?.addEventListener('click', () => form(null))
  on(root, 'click', '[data-edit]', (e, b) => form(c.kt_items.find((k) => String(k.id) === b.dataset.edit)))
  on(root, 'click', '[data-doc]', (e, b) => download(`${X}/kt/documents/${b.dataset.doc}/download`, b.dataset.name).catch((err) => toast.error('Download failed', err.message)))
}

async function interviewTab(panel, c, load) {
  render(panel, html`<div data-root>${skeletonRows(4)}</div>`)
  const root = $('[data-root]', panel)
  let m
  let i = null
  try {
    m = await meta()
    if (c.can.read_interview && c.interview_done) i = await api.get(`${X}/cases/${c.id}/interview`)
  } catch (err) { return render(root, alertBox('error', err.message)) }
  if (c.interview_done && !(c.can.manage && c.can.read_interview)) return render(root, alertBox('success', 'Exit interview completed', 'Thank you. Answers are visible to HR and Admin only.'))
  const yn = (name, label, value) => field({ label, name, type: 'select', value: value == null ? '' : String(value), options: [{ value: '', label: 'Prefer not to say' }, { value: 'true', label: 'Yes' }, { value: 'false', label: 'No' }] })
  render(root, html`<section class="card"><div class="card-header"><div><h3 class="card-title">Exit interview</h3><p class="card-desc">Answers are visible to HR and Admin only.${i ? ` Completed ${formatDate(i.conducted_on)}.` : ''}</p></div></div>
    <div class="card-body"><form class="stack" novalidate data-f>
      ${field({ label: 'Main reason for leaving', name: 'primary_reason', type: 'select', required: true, value: i?.primary_reason || '', options: [{ value: '', label: 'Choose a reason' }, ...Object.entries(m.reasons).map(([value, label]) => ({ value, label }))] })}
      ${checkboxGroup({ name: 'reasons', legend: 'Other reasons', options: Object.entries(m.reasons).map(([value, label]) => ({ value, label, checked: i?.reasons.includes(value) })) })}
      <div class="grid-3">${Object.entries(m.rating_topics).map(([k, label]) => field({ label: `${label} (1-5)`, name: `r_${k}`, type: 'select', value: i?.ratings[k] || '', options: [{ value: '', label: '—' }, ...[1, 2, 3, 4, 5].map((n) => ({ value: n, label: String(n) }))] }))}</div>
      <div class="grid-2">${yn('would_recommend', 'Would you recommend us as an employer?', i?.would_recommend)}${yn('would_rejoin', 'Would you consider rejoining?', i?.would_rejoin)}</div>
      ${field({ label: 'What did you like most?', name: 'liked', type: 'textarea', value: i?.liked, attrs: 'rows="2"' })}${field({ label: 'What should we improve?', name: 'improve', type: 'textarea', value: i?.improve, attrs: 'rows="2"' })}
      ${field({ label: 'Anything else', name: 'comments', type: 'textarea', value: i?.comments, attrs: 'rows="2"' })}<div data-error></div>
      <div>${btn(i ? 'Save changes' : 'Submit interview', { type: 'submit', icon: 'send' })}</div></form></div></section>`)
  const f = $('[data-f]', root)
  f.addEventListener('submit', (e) => {
    e.preventDefault()
    const v = formData(f)
    if (!v.primary_reason) return setFieldErrors(f, { primary_reason: 'Choose the main reason' })
    const bool = (x) => (x === 'true' ? true : x === 'false' ? false : null)
    const body = { primary_reason: v.primary_reason, reasons: checkedValues(f, 'reasons'), would_recommend: bool(v.would_recommend), would_rejoin: bool(v.would_rejoin), liked: v.liked || '', improve: v.improve || '', comments: v.comments || '',
      ratings: Object.fromEntries(Object.keys(m.rating_topics).filter((k) => v[`r_${k}`]).map((k) => [k, Number(v[`r_${k}`])])) }
    withBusy($('button[type=submit]', f), async () => {
      try { await api.put(`${X}/cases/${c.id}/interview`, body); toast.success('Exit interview saved'); load('interview') } catch (err) { render($('[data-error]', f), alertBox('error', 'Not saved', err.message)) }
    })
  })
}

function settlementTab(panel, c, load) {
  const s = c.settlement
  const manage = c.can.manage
  const act = (button, path, body, done) => withBusy(button, async () => { try { await api.post(`${X}/cases/${c.id}/settlement${path}`, body); toast.success(done); load('settlement') } catch (err) { toast.error('Not done', err.message) } })
  const block = (title, rows, total) => html`<section class="card"><div class="card-header"><h3 class="card-title">${title}</h3></div><div class="card-body"><ul class="list-divided">${rows.map((l) => html`<li class="list-row justify-between"><span class="min-w-0"><span class="block">${l.label}</span>
    ${l.note ? html`<span class="block muted text-xs">${l.note}</span>` : ''}</span><span class="mono">${formatCurrency(l.amount)}</span></li>`)}${rows.length ? '' : html`<li class="list-row muted">None</li>`}
    <li class="list-row justify-between bold"><span>Total</span><span class="mono">${formatCurrency(total)}</span></li></ul></div></section>`
  render(panel, html`<div class="stack" data-root>${manage && c.status === 'notice' ? html`<div class="toolbar">
      ${!s || s.status === 'draft' ? btn(s ? 'Recalculate' : 'Calculate settlement', { icon: 'calculator', variant: s ? 'outline' : 'primary', attrs: 'data-compute' }) : ''}
      ${s?.status === 'draft' ? html`${btn('Add or edit lines', { variant: 'outline', icon: 'plus', attrs: 'data-manual' })}${btn('Send for approval', { icon: 'send', attrs: 'data-submit' })}` : ''}</div>` : ''}
    ${s ? html`<section class="card card-pad"><div class="offer-head"><div><p class="muted text-sm">${s.net < 0 ? 'Recoverable from the employee' : 'Net payable'}</p><p class="text-lg bold" data-net>${formatCurrency(Math.abs(s.net))}</p></div><span class="toolbar">${fnfStatus(s.status)}${s.paid_on ? badge(`Paid ${formatDate(s.paid_on)}`, 'success', { icon: 'check' }) : ''}</span></div>
        <p class="muted text-xs mt-2">Calculated ${formatDateTime(s.computed_at)} for last working day ${formatDate(s.calculation.last_working_day)}${s.payment_reference ? ` · reference ${s.payment_reference}` : ''}</p>
        ${s.status === 'pending' && s.approval_request_id ? html`<a class="btn btn-outline btn-sm mt-2" href="#/approvals/${s.approval_request_id}">Open approval</a>` : ''}
        ${manage && s.status === 'approved' && !s.paid_on ? html`<div class="mt-2">${btn('Mark as paid', { size: 'sm', icon: 'banknote', attrs: 'data-paid' })}</div>` : ''}</section>
      <div class="grid-2">${block('Earnings', s.earnings, s.total_earnings)}${block('Deductions and recoveries', s.deductions, s.total_deductions)}</div>
      ${s.calculation.gratuity?.eligible === false ? alertBox('info', 'No gratuity', s.calculation.gratuity.note) : ''}
      ${alertBox('info', 'Income tax', 'TDS is not calculated. Add it as a deduction line if it applies.')}`
    : html`<div class="card">${emptyState({ icon: 'hand-coins', title: 'Settlement not calculated', description: 'Pending salary, leave encashment, gratuity and recoveries are worked out from payroll, leave, clearance and the exit policy.' })}</div>`}</div>`)
  $('[data-compute]', panel)?.addEventListener('click', (e) => act(e.currentTarget, '', {}, 'Settlement calculated'))
  $('[data-submit]', panel)?.addEventListener('click', (e) => act(e.currentTarget, '/submit', {}, 'Settlement sent for approval'))
  $('[data-manual]', panel)?.addEventListener('click', () => manualForm(c, load))
  $('[data-paid]', panel)?.addEventListener('click', () => {
    const m = openModal({ title: 'Mark as paid', size: 'sm', body: html`<form class="stack" novalidate data-f>${field({ label: 'Paid on', name: 'paid_on', type: 'date', required: true })}${field({ label: 'Payment reference', name: 'payment_reference', required: true, placeholder: 'NEFT 12345' })}</form>`,
      footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Save', { icon: 'save', attrs: 'data-go' })}` })
    $('[data-go]', m.el).addEventListener('click', (e) => withBusy(e.currentTarget, async () => {
      const f = $('[data-f]', m.el)
      const v = formData(f)
      if (!v.paid_on) return setFieldErrors(f, { paid_on: 'Choose the date' })
      try { await api.post(`${X}/cases/${c.id}/settlement/paid`, v); m.close(); toast.success('Marked as paid'); load('settlement') } catch (err) { setFieldErrors(f, { payment_reference: err.message }) }
    }))
  })
}

function manualForm(c, load) {
  const rows = c.settlement.manual.map((x) => ({ ...x }))
  const m = openModal({ title: 'Bonus, tax and other lines', size: 'lg', body: html`<div class="stack"><div data-rows></div><div>${btn('Add line', { variant: 'outline', size: 'sm', icon: 'plus', attrs: 'data-add' })}</div><div data-error></div></div>`,
    footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Save lines', { icon: 'save', attrs: 'data-go' })}` })
  const host = $('[data-rows]', m.el)
  const sync = () => $$('[data-line]', host).forEach((el, n) => { rows[n] = { kind: $('[name=kind]', el).value, label: $('[name=label]', el).value.trim(), amount: Number($('[name=amount]', el).value) } })
  const draw = () => render(host, html`${rows.map((r, n) => html`<form class="q-card" data-line novalidate><div class="grid-3">${field({ label: 'Type', name: 'kind', type: 'select', value: r.kind, options: [{ value: 'earning', label: 'Earning' }, { value: 'deduction', label: 'Deduction' }] })}
    ${field({ label: 'Description', name: 'label', value: r.label })}${field({ label: 'Amount (₹)', name: 'amount', type: 'number', value: r.amount || '', attrs: 'min="0" step="0.01"' })}</div>
    ${btn(`Remove line ${n + 1}`, { variant: 'ghost', size: 'sm', icon: 'trash-2', iconOnly: true, attrs: `data-rm="${n}"` })}</form>`)}`)
  if (!rows.length) rows.push({ kind: 'earning', label: '', amount: 0 })
  draw()
  on(host, 'submit', 'form', (e) => e.preventDefault())
  on(host, 'click', '[data-rm]', (e, b) => { sync(); rows.splice(Number(b.dataset.rm), 1); draw() })
  $('[data-add]', m.el).addEventListener('click', () => { sync(); rows.push({ kind: 'deduction', label: '', amount: 0 }); draw() })
  $('[data-go]', m.el).addEventListener('click', (e) => withBusy(e.currentTarget, async () => {
    sync()
    const lines = rows.filter((r) => r.label || r.amount)
    if (lines.some((r) => !r.label || !(r.amount > 0))) return render($('[data-error]', m.el), alertBox('error', 'Every line needs a description and an amount above zero'))
    try { await api.put(`${X}/cases/${c.id}/settlement/manual`, { lines }); m.close(); toast.success('Lines saved'); load('settlement') } catch (err) { render($('[data-error]', m.el), alertBox('error', 'Not saved', err.message)) }
  }))
}

function lettersTab(panel, c, load) {
  const titles = { relieving: 'Relieving letter', experience: 'Experience letter' }
  render(panel, html`<div class="grid-2" data-root>${Object.entries(titles).map(([kind, title]) => {
    const l = c.letters.find((x) => x.kind === kind && x.filename)
    return html`<section class="card card-pad stack-sm"><h3 class="card-title">${ico('file-check')} ${title}</h3><p class="muted text-sm">${l ? `Generated ${formatDateTime(l.generated_at)}` : 'Not generated yet'}</p>
      <div class="toolbar">${l ? btn(`Download ${title.toLowerCase()}`, { variant: 'outline', size: 'sm', icon: 'download', attrs: html`data-dl="${kind}" data-name="${l.filename}"` }) : ''}
        ${c.can.manage ? btn(`${l ? 'Regenerate' : 'Generate'} ${title.toLowerCase()}`, { size: 'sm', icon: 'file-pen-line', variant: l ? 'outline' : 'primary', attrs: `data-gen="${kind}"` }) : ''}</div></section>`
  })}</div>`)
  const root = $('[data-root]', panel)
  on(root, 'click', '[data-dl]', (e, b) => download(`${X}/cases/${c.id}/letters/${b.dataset.dl}/download`, b.dataset.name).catch((err) => toast.error('Download failed', err.message)))
  on(root, 'click', '[data-gen]', async (e, b) => {
    const kind = b.dataset.gen
    let draft
    await withBusy(b, async () => { try { draft = await api.get(`${X}/cases/${c.id}/letters/${kind}/draft`) } catch (err) { toast.error('Not available', err.message) } })
    if (!draft) return
    const m = openModal({ title: titles[kind], size: 'lg', description: 'Check the text, then create the PDF. It is saved to the employee\'s documents.', body: html`<form novalidate data-f>${field({ label: 'Letter text', name: 'body', type: 'textarea', value: draft.body, attrs: 'rows="16"' })}</form>`,
      footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Create PDF', { icon: 'file-check', attrs: 'data-go' })}` })
    $('[data-go]', m.el).addEventListener('click', (ev) => withBusy(ev.currentTarget, async () => {
      const f = $('[data-f]', m.el)
      try { await api.post(`${X}/cases/${c.id}/letters/${kind}`, { body: formData(f).body }); m.close(); toast.success(`${titles[kind]} created`); load('letters') } catch (err) { setFieldErrors(f, { body: err.message }) }
    }))
  })
}
