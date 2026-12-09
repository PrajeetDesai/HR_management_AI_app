/** Exits: resign, follow exits in your scope, clear departments, receive handovers, reasons for leaving. */
import { api, download } from '../../api.js'
import { auth } from '../../auth.js'
import { $, formData, html, on, render } from '../../dom.js'
import { formatDate, todayISO } from '../../format.js'
import { alertBox, badge, btn, chart, checklist, checklistValues, descriptionList, emptyState, field, ico, kpiCard, openDrawer, pagedList, progressBar,
  setFieldErrors, skeletonRows, tabs, toast, withBusy } from '../../ui.js'
import { choosePerson } from '../people.js'
import { DEPT, X, clearanceStatus, exitStatus, fnfStatus, heading, isHR, ktStatus, readsInterviews } from './common.js'

export async function exitsPage(main, params, query = {}) {
  const hr = isHR()
  render(main, html`${heading('Exits', 'Resignations, notice, clearance and settlement - one timeline per exit.',
    html`${auth.user.employee_id ? btn('Resign', { variant: 'outline', icon: 'door-open', attrs: 'data-resign' }) : ''}${hr ? btn('Record an exit', { icon: 'plus', attrs: 'data-record' }) : ''}`)}<div data-tabs></div>`)
  const items = [{ id: 'exits', label: 'Exits', icon: 'door-open' }, { id: 'clearances', label: 'My clearances', icon: 'badge-check' },
    { id: 'handovers', label: 'Handovers to me', icon: 'book-open-check' }, readsInterviews() && { id: 'reasons', label: 'Reasons for leaving', icon: 'chart-column' }].filter(Boolean)
  const views = { exits: list, clearances, handovers, reasons }
  const t = tabs($('[data-tabs]', main), { tabs: items, active: items.some((i) => i.id === query.tab) ? query.tab : undefined, onChange: (id, panel) => views[id](panel) })
  $('[data-resign]', main)?.addEventListener('click', (e) => resignForm(e.currentTarget, () => t.select('exits')))
  $('[data-record]', main)?.addEventListener('click', () => recordForm(() => t.select('exits')))
}

async function list(panel) {
  const paged = pagedList(panel, { skeletons: 4, search: auth.user.role === 'employee' ? '' : 'Name or code…',
    toolbar: html`<label class="sr-only" for="ex-st">Status</label><select class="select" id="ex-st" data-st>
      ${[['', 'All exits'], ['pending', 'Awaiting approval'], ['notice', 'Serving notice'], ['completed', 'Completed'], ['rejected', 'Not accepted'], ['withdrawn', 'Withdrawn']].map(([v, l]) => html`<option value="${v}">${l}</option>`)}</select>`,
    fetch: (p) => api.get(`${X}/cases`, { ...p, status: $('[data-st]', panel).value }),
    empty: { icon: 'door-open', title: 'No exits', description: 'Resignations and other exits you can see appear here.' },
    draw: (rows) => html`<div class="card"><ul class="list-divided">${rows.map((c) => html`<li><a class="list-row-link wrap" href="#/compliance-exit/exits/${c.id}">
        <span class="flex-1 min-w-0"><span class="block bold">${c.employee.full_name} <span class="mono muted">${c.employee.employee_code}</span></span>
          <span class="block muted text-xs">${c.kind_label} · ${c.designation || c.employee.department || ''} · last day ${formatDate(c.last_working_day)}</span>
          ${c.status === 'notice' ? html`<span class="block muted text-xs">Clearance ${c.clearance_done}/${c.clearance_total}${c.kt_total ? ` · handover ${c.kt_done}/${c.kt_total}` : ''}${c.interview_done ? ' · interview done' : ''}</span>` : ''}</span>
        ${c.is_own ? badge('You', 'outline') : ''}${c.settlement_status && c.status === 'notice' && isHR() ? fnfStatus(c.settlement_status) : ''}${exitStatus(c.status)}${ico('chevron-right')}</a></li>`)}</ul></div>` })
  $('[data-st]', panel).addEventListener('change', () => paged.load({ resetPage: true }))
}

async function resignForm(button, done) {
  let p
  await withBusy(button, async () => { try { p = await api.get(`${X}/preview`) } catch (err) { toast.error('Not available', err.message) } })
  if (!p) return
  const d = openDrawer({ title: 'Submit resignation', description: 'Your manager, their manager and HR approve it. You can withdraw until it is approved.', body: html`<form id="rs-form" class="stack" novalidate>
    ${descriptionList([['Notice period', `${p.notice_days} days`], ['Last working day by policy', formatDate(p.last_working_day)]])}
    ${field({ label: 'Reason', name: 'reason', type: 'textarea', attrs: 'rows="4" maxlength="2000"' })}
    ${field({ label: 'Requested last working day (optional)', name: 'requested_last_day', type: 'date', hint: 'HR confirms any change. Leaving early may mean a notice recovery.', attrs: `min="${p.resignation_date}"` })}<div data-error></div></form>`,
    footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Submit resignation', { type: 'submit', icon: 'send', attrs: 'form="rs-form"' })}` })
  const f = $('#rs-form', d.body)
  f.addEventListener('submit', (e) => {
    e.preventDefault()
    const v = formData(f)
    withBusy($('button[type=submit]', d.el), async () => {
      try { await api.post(`${X}/resign`, { reason: v.reason || '', requested_last_day: v.requested_last_day || null }); d.close(); toast.success('Resignation submitted', 'Sent for approval.'); done() } catch (err) { render($('[data-error]', f), alertBox('error', 'Not submitted', err.message)) }
    })
  })
}

async function recordForm(done) {
  let who
  try { who = await choosePerson({ load: (search) => api.get(`${X}/kt/people`, { search }) }) } catch (err) { return toast.error('Not available', err.message) }
  const d = openDrawer({ title: 'Record an exit', description: 'For exits that are not resignations. The exit starts straight away, without an approval chain.', body: html`<form id="rec-form" class="stack" novalidate>
    ${field({ label: 'Employee', name: 'employee_id', type: 'select', options: who.options })}
    ${field({ label: 'Type', name: 'kind', type: 'select', options: [{ value: 'termination', label: 'Termination' }, { value: 'retirement', label: 'Retirement' }, { value: 'contract_end', label: 'End of contract' }, { value: 'death', label: 'Death in service' }] })}
    <div class="grid-2">${field({ label: 'Notice date', name: 'resignation_date', type: 'date', value: todayISO(), required: true })}${field({ label: 'Last working day', name: 'last_working_day', type: 'date', value: todayISO(), required: true })}</div>
    ${field({ label: 'Notes', name: 'reason', type: 'textarea', attrs: 'rows="3"' })}<div data-error></div></form>`,
    footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Record exit', { type: 'submit', icon: 'save', attrs: 'form="rec-form"' })}` })
  const f = $('#rec-form', d.body)
  who.bind($('[name=employee_id]', f))
  f.addEventListener('submit', (e) => {
    e.preventDefault()
    const v = formData(f)
    if (!v.resignation_date || !v.last_working_day) return setFieldErrors(f, { resignation_date: v.resignation_date ? '' : 'Choose a date', last_working_day: v.last_working_day ? '' : 'Choose a date' })
    withBusy($('button[type=submit]', d.el), async () => {
      try { await api.post(`${X}/cases`, { ...v, employee_id: Number(v.employee_id), reason: v.reason || '' }); d.close(); toast.success('Exit recorded'); done() } catch (err) { render($('[data-error]', f), alertBox('error', 'Not recorded', err.message)) }
    })
  })
}

/** Edit one department's clearance in a drawer (also used by the exit detail page). */
export async function clearanceDrawer(c, title, done, { assignees = null } = {}) {
  const d = openDrawer({ title: `${DEPT[c.department][0]} clearance`, description: title, body: html`<form id="cl-form" class="stack" novalidate>
    ${checklist({ name: 'items', legend: 'Checklist', items: c.items, disabled: c.status === 'cleared' })}
    ${assignees ? field({ label: 'Assigned to', name: 'assignee_id', type: 'select', value: c.assignee?.id || '', options: assignees.options }) : ''}
    ${field({ label: 'Recovery amount (₹)', name: 'recovery_amount', type: 'number', value: c.recovery_amount || '', attrs: 'min="0" step="0.01"', hint: 'Deducted in the full and final settlement.' })}
    ${field({ label: 'Remarks', name: 'remarks', type: 'textarea', value: c.remarks, attrs: 'rows="2"' })}<div data-error></div></form>`,
    footer: html`${c.status === 'cleared' ? btn('Reopen', { variant: 'outline', icon: 'undo-2', attrs: 'data-go="reopen"' }) : html`${btn('Save', { variant: 'outline', icon: 'save', attrs: 'data-go="save"' })}${btn('Mark cleared', { icon: 'badge-check', attrs: 'data-go="clear"' })}`}` })
  const f = $('#cl-form', d.body)
  assignees?.bind($('[name=assignee_id]', f))
  f.addEventListener('submit', (e) => e.preventDefault())
  on(d.el, 'click', '[data-go]', (e, b) => withBusy(b, async () => {
    const v = formData(f)
    const body = b.dataset.go === 'reopen' ? { cleared: false } : { items: checklistValues(f, 'items', c.items), remarks: v.remarks || '', recovery_amount: Number(v.recovery_amount || 0) }
    if (b.dataset.go === 'clear') body.cleared = true
    if (assignees && b.dataset.go !== 'reopen') body.assignee_id = v.assignee_id ? Number(v.assignee_id) : null
    try { await api.patch(`${X}/clearances/${c.id}`, body); d.close(); toast.success(b.dataset.go === 'clear' ? 'Department cleared' : 'Clearance saved'); done() } catch (err) { render($('[data-error]', f), alertBox('error', 'Not saved', err.message)) }
  }))
}

async function clearances(panel) {
  const paged = pagedList(panel, { search: auth.user.role === 'employee' ? '' : 'Name or code…', fetch: (p) => api.get(`${X}/clearances/mine`, p),
    empty: { icon: 'badge-check', title: 'Nothing to clear', description: 'Clearances assigned to you appear here.' },
    draw: (rows) => html`<div class="card"><ul class="list-divided">${rows.map((c) => html`<li class="list-row wrap"><span class="icon-tile tone-info">${ico(DEPT[c.department][1])}</span>
        <div class="flex-1 min-w-0"><p class="bold">${c.employee.full_name} · ${DEPT[c.department][0]}</p><p class="muted text-xs">Last day ${formatDate(c.last_working_day)} · ${c.items.filter((i) => i.done).length}/${c.items.length} done</p></div>
        ${clearanceStatus(c.status)}${btn(`Open ${DEPT[c.department][0]} clearance for ${c.employee.full_name}`, { variant: 'ghost', size: 'sm', icon: 'pencil', iconOnly: true, attrs: `data-open="${c.id}"` })}</li>`)}</ul></div>` })
  on(paged.root, 'click', '[data-open]', (e, b) => { const c = paged.items().find((x) => String(x.id) === b.dataset.open); clearanceDrawer(c, c.employee.full_name, () => paged.load()) })
}

async function handovers(panel) {
  render(panel, html`<div data-root>${skeletonRows(3)}</div>`)
  const root = $('[data-root]', panel)
  let rows
  try { rows = await api.get(`${X}/kt/mine`) } catch (err) { return render(root, alertBox('error', err.message)) }
  render(root, rows.length ? html`<div class="card"><ul class="list-divided">${rows.map((k) => html`<li class="list-row wrap"><div class="flex-1 min-w-0"><p class="bold">${k.title}</p>
      <p class="muted text-xs">From ${k.from}${k.due_date ? ` · due ${formatDate(k.due_date)}` : ''}</p>${k.description ? html`<p class="text-sm">${k.description}</p>` : ''}
      ${k.documents.map((d) => btn(d.name, { variant: 'ghost', size: 'sm', icon: 'download', attrs: html`data-doc="${d.id}" data-name="${d.name}"` }))}</div>${ktStatus(k.status)}</li>`)}</ul></div>`
    : html`<div class="card">${emptyState({ icon: 'book-open-check', title: 'No handovers', description: 'Knowledge transfer items assigned to you appear here.', compact: true })}</div>`)
  on(root, 'click', '[data-doc]', (e, b) => download(`${X}/kt/documents/${b.dataset.doc}/download`, b.dataset.name).catch((err) => toast.error('Download failed', err.message)))
}

async function reasons(panel) {
  render(panel, html`<div data-root>${skeletonRows(4)}</div>`)
  const root = $('[data-root]', panel)
  let s
  try { s = await api.get(`${X}/interviews/summary`) } catch (err) { return render(root, alertBox('error', err.message)) }
  if (!s.count) return render(root, html`<div class="card">${emptyState({ icon: 'chart-column', title: 'No exit interviews yet', description: 'Reasons for leaving appear here once interviews are completed.' })}</div>`)
  render(root, html`<div class="stack"><div class="grid-4">${kpiCard({ label: 'Interviews', value: s.count, icon: 'message-square' })}
      ${kpiCard({ label: 'Average tenure', value: s.avg_tenure_months, format: 'months', icon: 'timer' })}
      ${kpiCard({ label: 'Would recommend', value: s.would_recommend, format: 'percent', icon: 'thumbs-up' })}
      ${kpiCard({ label: 'Would rejoin', value: s.would_rejoin, format: 'percent', icon: 'undo-2' })}</div>
    <div class="grid-2"><section class="card"><div class="card-header"><h2 class="card-title">Main reason for leaving</h2></div><div class="card-body"><div data-chart></div></div></section>
    <section class="card"><div class="card-header"><h2 class="card-title">Average ratings</h2></div><div class="card-body stack-sm">${Object.entries(s.ratings).map(([k, v]) => html`<div><p class="text-sm">${k}: <strong>${v ?? '—'}</strong>${v ? ' / 5' : ''}</p>${progressBar((v || 0) * 20, { label: `${k} rating`, showValue: false })}</div>`)}</div></section></div></div>`)
  chart($('[data-chart]', root), { type: 'bar', horizontal: true, title: 'Main reason for leaving', labels: s.reasons.map((r) => r.label), datasets: [{ label: 'Exits', data: s.reasons.map((r) => r.count) }] })
}
