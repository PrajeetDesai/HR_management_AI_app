/** Leave (3.3): apply, balances, my requests, team calendar, holidays, HR's balance adjustments and leave types. */
import { api } from '../../api.js'
import { auth } from '../../auth.js'
import { $, formData, html, on, render } from '../../dom.js'
import { formatDate } from '../../format.js'
import {
  alertBox, badge, btn, confirmDialog, emptyState, field, ico, monthCalendar, openDrawer, setFieldErrors, skeletonRows, tabs, toast, withBusy,
} from '../../ui.js'
import { choosePerson } from '../people.js'
import { heading, isHR, isoDate, statusChip, ymNow } from './common.js'

export async function leavePage(main, params, query = {}) {
  const me = auth.user.employee_id
  render(main, html`${heading('Leave', 'Apply for leave, see your balances and who is away.', me ? btn('Apply for leave', { icon: 'plus', attrs: 'data-apply' }) : '', '#/attendance-payroll/leave')}<div data-tabs></div>`)
  const items = [me && { id: 'mine', label: 'My leave', icon: 'user' }, auth.user.role !== 'employee' && { id: 'team', label: 'Team calendar', icon: 'calendar-days' },
    { id: 'holidays', label: 'Holidays', icon: 'calendar-range' }, isHR() && { id: 'balances', label: 'Balances', icon: 'scale' },
    isHR() && { id: 'types', label: 'Leave types', icon: 'settings' }].filter(Boolean)
  const renderers = { mine, team, holidays, balances, types }
  const t = tabs($('[data-tabs]', main), { tabs: items, active: query.tab || items[0].id, onChange: (id, panel) => renderers[id](panel) })
  $('[data-apply]', main)?.addEventListener('click', () => applyForm(() => t.select('mine')))
}

async function mine(panel) {
  render(panel, html`<div class="grid-4 stagger mb-6" data-bal>${skeletonRows(1, 'sk-block')}</div><section class="card"><div class="card-header"><h2 class="card-title">My requests</h2></div><div class="card-body" data-reqs></div></section>`)
  try {
    const b = await api.get('/leave/balances')
    render($('[data-bal]', panel), html`${b.balances.map((x) => html`<div class="card kpi"><div class="kpi-top"><span class="kpi-label">${x.leave_type.name}</span><span class="kpi-icon tone-${x.leave_type.paid ? 'primary' : 'warning'}">${ico('calendar-range')}</span></div>
      <p class="kpi-value">${x.available ?? '—'}</p><div class="kpi-meta"><span class="muted">${x.leave_type.paid ? `${x.used} used · ${x.pending} pending · ${x.accrued} accrued` : 'Unpaid - reduces salary'}</span></div></div>`)}`)
  } catch (err) { render($('[data-bal]', panel), alertBox('error', err.message)) }
  const box = $('[data-reqs]', panel)
  const load = async () => {
    const reqs = await api.get('/leave/requests', { mine: true })
    render(box, reqs.length ? html`<ul class="list-divided">${reqs.map((r) => html`<li class="list-row wrap">
        <div class="flex-1 min-w-0"><p class="bold">${r.leave_type.name} · ${r.days} day${r.days === 1 ? '' : 's'}${r.half_day ? ' (half day)' : ''}</p>
          <p class="muted text-xs">${formatDate(r.start_date)}${r.end_date !== r.start_date ? ` – ${formatDate(r.end_date)}` : ''}${r.reason ? ` · ${r.reason}` : ''}</p></div>
        ${statusChip(r.status)}${['pending', 'approved'].includes(r.status) && new Date(r.start_date) > new Date() ? btn('Cancel', { size: 'sm', variant: 'ghost', attrs: `data-cancel="${r.id}"` }) : ''}</li>`)}</ul>`
      : emptyState({ icon: 'calendar-range', title: 'No leave requests', description: 'Use Apply for leave. Your manager approves it in Approvals.', compact: true }))
  }
  on(box, 'click', '[data-cancel]', async (e, b) => {
    if (!(await confirmDialog({ title: 'Cancel this leave?', description: 'The days go back to your balance.', confirmLabel: 'Cancel leave', danger: true }))) return
    try { await api.post(`/leave/requests/${b.dataset.cancel}/cancel`, {}); toast.success('Leave cancelled'); mine(panel) } catch (err) { toast.error('Not cancelled', err.message) }
  })
  load()
}

async function applyForm(done) {
  const typesList = (await api.get('/leave/types')).filter((t) => t.is_active)
  const today = isoDate(new Date())
  const d = openDrawer({ title: 'Apply for leave', description: 'Your reporting manager approves the request. Weekly offs and holidays are not counted.',
    body: html`<form id="leave-form" class="stack" novalidate>
      ${field({ label: 'Leave type', name: 'leave_type_id', type: 'select', required: true, options: typesList.map((t) => ({ value: t.id, label: t.name })) })}
      <div class="grid-2">${field({ label: 'From', name: 'start_date', type: 'date', value: today, required: true })}${field({ label: 'To', name: 'end_date', type: 'date', value: today, required: true })}</div>
      <label class="check-inline"><input type="checkbox" class="checkbox" name="half_day"> Half day</label>
      ${field({ label: 'Reason', name: 'reason', type: 'textarea', attrs: 'rows="3" maxlength="1000"' })}
      <div data-preview aria-live="polite"></div><div data-error></div></form>`,
    footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Submit request', { type: 'submit', icon: 'send', attrs: 'form="leave-form"' })}` })
  const form = $('#leave-form', d.body)
  const body = () => { const v = formData(form); return { leave_type_id: Number(v.leave_type_id), start_date: v.start_date, end_date: form.elements.half_day.checked ? v.start_date : v.end_date, half_day: form.elements.half_day.checked, reason: v.reason || '' } }
  const preview = async () => {
    try {
      const p = await api.post('/leave/requests/preview', body())
      render($('[data-preview]', form), p.paid ? alertBox(p.days > p.available ? 'warning' : 'info', `${p.days} working day(s)`, `Available balance: ${p.available}`)
        : alertBox('info', `${p.days} working day(s)`, 'Unpaid leave - salary is reduced for these days.'))
    } catch (err) { render($('[data-preview]', form), alertBox('warning', err.message)) }
  }
  form.addEventListener('change', preview)
  preview()
  form.addEventListener('submit', (e) => {
    e.preventDefault()
    withBusy($('button[type=submit]', d.el), async () => {
      try { await api.post('/leave/requests', body()); d.close(); toast.success('Leave requested', 'Your manager has been notified.'); done() } catch (err) {
        setFieldErrors(form, err.fields)
        render($('[data-error]', form), alertBox('error', 'Not submitted', err.message))
      }
    })
  })
}

async function team(panel) {
  let ym = ymNow()
  render(panel, html`<div class="toolbar mb-4"><label class="field-label" for="tc-month">Month</label><input class="input" type="month" id="tc-month" data-month value="${ym}"></div>
    <div class="split"><section class="card card-pad" data-cal></section><section class="card"><div class="card-header"><h2 class="card-title">Who is away</h2></div><div class="card-body" data-list></div></section></div>`)
  const load = async () => {
    const r = await api.get('/leave/calendar', { month: ym })
    const [y, m] = ym.split('-').map(Number)
    const days = {}
    for (const h of r.holidays) days[h.day] = { tone: 'primary', label: h.name }
    for (const it of r.items) {
      for (let d = new Date(`${it.start_date}T00:00`); d <= new Date(`${it.end_date}T00:00`); d.setDate(d.getDate() + 1)) {
        if (d.getMonth() + 1 !== m) continue
        const key = isoDate(d)
        const prev = days[key]?.names || []
        days[key] = { tone: it.status === 'approved' ? 'info' : 'warning', names: [...prev, it.employee.full_name.split(' ')[0]] }
        days[key].label = days[key].names.length > 2 ? `${days[key].names.length} away` : days[key].names.join(', ')
        days[key].title = days[key].names.join(', ')
      }
    }
    render($('[data-cal]', panel), html`${monthCalendar({ year: y, month: m, days, label: 'Team leave' })}<p class="legend mt-4"><span class="l-info">Approved</span><span class="l-warning">Pending</span><span class="l-primary">Holiday</span></p>`)
    render($('[data-list]', panel), r.items.length ? html`<ul class="list-divided">${r.items.map((i) => html`<li class="list-row wrap"><div class="flex-1 min-w-0"><p class="bold">${i.employee.full_name}</p>
      <p class="muted text-xs">${i.leave_type.name} · ${formatDate(i.start_date)}${i.end_date !== i.start_date ? ` – ${formatDate(i.end_date)}` : ''} · ${i.days} d</p></div>${statusChip(i.status)}
      ${i.status === 'pending' && auth.can('approvals') ? html`<a class="btn btn-ghost btn-sm" href="#/approvals/${i.approval_request_id}">Review</a>` : ''}</li>`)}</ul>`
      : html`<p class="muted text-sm">Nobody is on leave this month.</p>`)
  }
  $('[data-month]', panel).addEventListener('change', (e) => { ym = e.target.value || ymNow(); load() })
  load().catch((err) => render($('[data-cal]', panel), alertBox('error', err.message)))
}

async function holidays(panel) {
  const year = new Date().getFullYear()
  const load = async () => {
    const list = await api.get('/leave/holidays', { year })
    render(panel, html`<section class="card"><div class="card-header"><h2 class="card-title">Holidays ${year}</h2></div><div class="card-body">
      ${isHR() ? html`<form class="inline-form mb-4" novalidate data-add>${field({ label: 'Date', name: 'day', type: 'date', required: true })}${field({ label: 'Holiday', name: 'name', required: true })}${btn('Add', { type: 'submit', variant: 'outline', icon: 'plus' })}</form>` : ''}
      ${list.length ? html`<ul class="list-divided">${list.map((h) => html`<li class="list-row"><span class="icon-tile tone-primary">${ico('calendar-days')}</span><div class="flex-1"><p class="bold">${h.name}</p><p class="muted text-xs">${formatDate(h.day)}</p></div>
        ${isHR() ? btn(`Remove ${h.name}`, { variant: 'ghost', size: 'sm', icon: 'trash-2', iconOnly: true, attrs: `data-del="${h.id}"` }) : ''}</li>`)}</ul>` : html`<p class="muted">No holidays yet.</p>`}</div></section>`)
    $('[data-add]', panel)?.addEventListener('submit', async (e) => {
      e.preventDefault()
      const v = formData(e.currentTarget)
      if (!v.day || !v.name) return setFieldErrors(e.currentTarget, { day: v.day ? '' : 'Pick the date', name: v.name ? '' : 'Name it' })
      try { await api.post('/leave/holidays', v); toast.success('Holiday added'); load() } catch (err) { setFieldErrors(e.currentTarget, { day: err.message }) }
    })
  }
  on(panel, 'click', '[data-del]', async (e, b) => { try { await api.delete(`/leave/holidays/${b.dataset.del}`); load() } catch (err) { toast.error('Not removed', err.message) } })
  load()
}

async function types(panel) {
  const list = await api.get('/leave/types')
  render(panel, html`<section class="card" data-root><div class="card-header"><div><h2 class="card-title">Leave types and accrual</h2><p class="card-desc">Monthly accrual adds quota/12 each month; yearly gives the full quota on 1 January.</p></div>
      ${btn('New leave type', { icon: 'plus', attrs: 'data-new' })}</div>
    <div class="card-body"><ul class="list-divided">${list.map((t) => html`<li class="list-row wrap"><div class="flex-1 min-w-0"><p class="bold">${t.name} <span class="mono">${t.code}</span> ${t.paid ? '' : badge('Unpaid', 'warning')}${t.is_active ? '' : badge('Inactive', 'secondary')}</p>
      <p class="muted text-xs">${t.paid ? `${t.annual_quota} days/year, ${t.accrual} accrual, carry forward up to ${t.carry_forward_max}` : 'No balance; reduces pay'} · ${t.allow_half_day ? 'half days allowed' : 'full days only'}</p></div>
      ${btn(`Edit ${t.name}`, { variant: 'ghost', size: 'sm', icon: 'pencil', iconOnly: true, attrs: `data-edit="${t.id}"` })}</li>`)}</ul></div></section>`)
  const root = $('[data-root]', panel) // drawn again after each save: its click handler goes with it
  const edit = (t = null) => {
    const d = openDrawer({ title: t ? `Edit ${t.name}` : 'New leave type', description: t ? '' : 'For example Paternity leave. It is offered to everyone from now on.',
      body: html`<form id="lt-form" class="stack" novalidate>
      <div class="grid-2">${field({ label: 'Name', name: 'name', value: t?.name || '', required: true })}${field({ label: 'Code', name: 'code', value: t?.code || '', required: true, hint: 'Up to 10 letters, for example PL' })}
        ${field({ label: 'Days per year', name: 'annual_quota', type: 'number', value: t?.annual_quota ?? 0, attrs: 'min="0" max="365" step="0.5"' })}
        ${field({ label: 'Accrual', name: 'accrual', type: 'select', value: t?.accrual || 'yearly', options: [{ value: 'yearly', label: 'Yearly' }, { value: 'monthly', label: 'Monthly' }] })}
        ${field({ label: 'Carry forward up to', name: 'carry_forward_max', type: 'number', value: t?.carry_forward_max ?? 0, attrs: 'min="0" max="365" step="0.5"' })}</div>
      <label class="check-inline"><input type="checkbox" class="checkbox" name="paid" ${!t || t.paid ? 'checked' : ''}> Paid leave</label>
      <label class="check-inline"><input type="checkbox" class="checkbox" name="allow_half_day" ${!t || t.allow_half_day ? 'checked' : ''}> Half days allowed</label>
      <label class="check-inline"><input type="checkbox" class="checkbox" name="is_active" ${!t || t.is_active ? 'checked' : ''}> Active</label></form>`,
      footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn(t ? 'Save' : 'Add leave type', { type: 'submit', icon: t ? 'save' : 'plus', attrs: 'form="lt-form"' })}` })
    $('#lt-form', d.body).addEventListener('submit', (ev) => {
      ev.preventDefault()
      const f = ev.currentTarget
      const v = formData(f)
      if (!v.name || !v.code) return setFieldErrors(f, { name: v.name ? '' : 'Name the leave type', code: v.code ? '' : 'Give it a short code' })
      const body = { name: v.name, code: v.code, annual_quota: Number(v.annual_quota || 0), accrual: v.accrual, carry_forward_max: Number(v.carry_forward_max || 0),
        paid: f.elements.paid.checked, allow_half_day: f.elements.allow_half_day.checked, is_active: f.elements.is_active.checked }
      withBusy($('button[type=submit]', d.el), async () => {
        try {
          await (t ? api.put(`/leave/types/${t.id}`, body) : api.post('/leave/types', body))
          d.close(); toast.success(t ? 'Leave type saved' : 'Leave type added'); types(panel)
        } catch (err) { setFieldErrors(f, Object.keys(err.fields || {}).length ? err.fields : { [err.status === 409 ? 'code' : 'name']: err.message }) }
      })
    })
  }
  $('[data-new]', root).addEventListener('click', () => edit())
  on(root, 'click', '[data-edit]', (e, b) => edit(list.find((x) => String(x.id) === b.dataset.edit)))
}

async function balances(panel) {
  const who = await choosePerson()
  const thisYear = new Date().getFullYear()
  render(panel, html`<section class="card"><div class="card-header"><div><h2 class="card-title">Leave balances</h2>
      <p class="card-desc">See anyone's balances. Set the days carried forward from last year, or correct a balance. Both are recorded in the audit log.</p></div></div>
    <div class="card-body"><form class="grid-2 mb-4" novalidate data-pick>${field({ label: 'Employee', name: 'employee_id', type: 'select', options: who.options })}
      ${field({ label: 'Year', name: 'year', type: 'select', value: thisYear, options: [thisYear + 1, thisYear, thisYear - 1].map((y) => ({ value: y, label: String(y) })) })}</form>
      <div data-list aria-live="polite"></div></div></section>`)
  const pick = $('[data-pick]', panel)
  who.bind($('[name=employee_id]', pick))
  const list = $('[data-list]', panel)
  const load = async () => {
    const v = formData(pick)
    if (!v.employee_id) return render(list, emptyState({ icon: 'users', title: 'Nobody to show', compact: true }))
    render(list, skeletonRows(3))
    let b
    try { b = await api.get('/leave/balances', { employee_id: v.employee_id, year: v.year }) } catch (err) { return render(list, alertBox('error', err.message)) }
    const paid = b.balances.filter((x) => x.leave_type.paid)
    render(list, html`<div data-root>${paid.length ? html`<ul class="list-divided">${paid.map((x) => html`<li class="list-row wrap"><div class="flex-1 min-w-0">
        <p class="bold">${x.leave_type.name} · ${x.available} available</p>
        <p class="muted text-xs">Carried forward ${x.opening} · accrued ${x.accrued} · adjusted ${x.adjusted > 0 ? '+' : ''}${x.adjusted} · used ${x.used} · pending ${x.pending}</p></div>
        ${btn(`Adjust ${x.leave_type.name}`, { variant: 'outline', size: 'sm', icon: 'pencil', attrs: `data-adjust="${x.leave_type.id}"` })}</li>`)}</ul>`
      : html`<p class="muted text-sm">No paid leave types.</p>`}</div>`)
    on($('[data-root]', list), 'click', '[data-adjust]', (e, btnEl) => {
      const x = paid.find((p) => String(p.leave_type.id) === btnEl.dataset.adjust)
      const d = openDrawer({ title: `Adjust ${x.leave_type.name}`, description: `${b.employee.full_name} · ${b.year}`, body: html`<form id="adj-form" class="stack" novalidate>
        ${field({ label: 'Carried forward from last year (days)', name: 'opening', type: 'number', value: x.opening, attrs: `min="0" max="${x.leave_type.carry_forward_max}" step="0.5"`,
          hint: `${x.leave_type.name} allows carrying forward up to ${x.leave_type.carry_forward_max} days.` })}
        ${field({ label: 'Correction (days, + or -)', name: 'adjusted', type: 'number', value: x.adjusted, attrs: 'min="-365" max="365" step="0.5"',
          hint: 'Replaces the correction set before. For example 2 adds two days; -1 takes one away.' })}<div data-error></div></form>`,
        footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Save', { type: 'submit', icon: 'save', attrs: 'form="adj-form"' })}` })
      $('#adj-form', d.body).addEventListener('submit', (ev) => {
        ev.preventDefault()
        const f = ev.currentTarget
        const a = formData(f)
        const changed = (name) => (a[name] === '' || Number(a[name]) === x[name] ? undefined : Number(a[name])) // only what HR changed is sent
        withBusy($('button[type=submit]', d.el), async () => {
          try {
            await api.post('/leave/balances/adjust', { employee_id: Number(v.employee_id), leave_type_id: x.leave_type.id, year: Number(v.year),
              opening: changed('opening'), adjusted: changed('adjusted') })
            d.close(); toast.success('Balance saved'); load()
          } catch (err) {
            setFieldErrors(f, err.fields)
            render($('[data-error]', f), alertBox('error', 'Not saved', err.message))
          }
        })
      })
    })
  }
  pick.addEventListener('change', load)
  load()
}
