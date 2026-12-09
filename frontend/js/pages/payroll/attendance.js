/** Attendance (3.1): daily list with flags, month calendar, overtime approvals (3.7), unusual patterns (Isolation Forest). */
import { api } from '../../api.js'
import { auth } from '../../auth.js'
import { $, debounce, formData, html, on, render } from '../../dom.js'
import { formatDate } from '../../format.js'
import {
  alertBox, btn, DataTable, emptyState, field, ico, kpiCard, monthCalendar, openModal, setFieldErrors, skeletonRows, tabs, toast, withBusy,
} from '../../ui.js'
import { DAY_LABELS, DAY_TONES, can, flagChips, heading, hm, hours, isHR, isoDate, statusChip, ymNow } from './common.js'

export async function attendancePage(main, params, query = {}) {
  const actions = isHR() ? btn('Process attendance', { variant: 'outline', icon: 'refresh-cw', attrs: 'data-process' }) : ''
  render(main, html`${heading('Attendance', 'Daily attendance with automatic late, absence and missing-punch flags.', actions)}<div data-tabs></div>`)
  $('[data-process]', main)?.addEventListener('click', processDialog)
  const team = auth.user.role !== 'employee'
  const items = [
    team && { id: 'daily', label: 'Daily', icon: 'list' },
    auth.user.employee_id && { id: 'calendar', label: 'My calendar', icon: 'calendar-days' },
    { id: 'overtime', label: 'Overtime', icon: 'timer' },
    (can('approve') || isHR()) && { id: 'patterns', label: 'Unusual patterns', icon: 'activity' },
  ].filter(Boolean)
  const renderers = { daily, calendar, overtime, patterns }
  tabs($('[data-tabs]', main), { tabs: items, active: query.tab && renderers[query.tab] ? query.tab : items[0].id, onChange: (id, panel) => renderers[id](panel) })
}

function processDialog() {
  const end = new Date(Date.now() - 864e5)
  const start = new Date(end.getFullYear(), end.getMonth(), 1)
  const m = openModal({ title: 'Process attendance', size: 'sm', description: 'Rebuild daily attendance from punches, approved leave and holidays. Manual corrections are kept.',
    body: html`<form class="stack" novalidate data-proc>${field({ label: 'From', name: 'start', type: 'date', value: isoDate(start), required: true })}
      ${field({ label: 'To', name: 'end', type: 'date', value: isoDate(end), required: true })}<div data-out></div></form>`,
    footer: html`${btn('Close', { variant: 'outline', attrs: 'data-close' })}${btn('Process', { icon: 'refresh-cw', attrs: 'data-go' })}` })
  $('[data-go]', m.el).addEventListener('click', (e) => withBusy(e.currentTarget, async () => {
    const v = formData($('[data-proc]', m.el))
    try {
      const r = await api.post('/attendance/process', { start: v.start, end: v.end })
      render($('[data-out]', m.el), alertBox('success', `${r.days} employee-days processed`,
        `${r.present || 0} present · ${r.absent || 0} absent · ${r.half_day || 0} half days · ${r.overtime || 0} new overtime entries`))
    } catch (err) { render($('[data-out]', m.el), alertBox('error', 'Not processed', err.message)) }
  }))
}

async function daily(panel) {
  render(panel, html`<div class="toolbar mb-4"><label class="field-label" for="att-day">Date</label>
      <input class="input narrow-date" type="date" id="att-day" data-day value="${isoDate(new Date(Date.now() - 864e5))}">
      <label class="sr-only" for="att-flag">Show</label><select class="select" id="att-flag" data-flag>
        ${[['', 'Everyone'], ['late', 'Late'], ['absent', 'Absent'], ['missing_punch', 'Missing punch'], ['half_day', 'Half day'], ['leave', 'On leave']].map(([v, l]) => html`<option value="${v}">${l}</option>`)}</select>
      <label class="sr-only" for="att-q">Search</label><input class="input" type="search" id="att-q" data-q placeholder="Name or code…"></div>
    <div class="grid-4 stagger mb-6" data-kpis></div><div data-table></div>`)
  const f = { day: $('[data-day]', panel).value, flag: '', search: '' }
  const table = new DataTable($('[data-table]', panel), {
    caption: 'Daily attendance', pageSize: 20,
    fetch: async (p) => {
      const res = await api.get('/attendance/daily', { ...p, ...f })
      const s = res.summary
      render($('[data-kpis]', panel), html`${kpiCard({ label: 'Present', value: s.present || 0, icon: 'user-check', tone: 'success' })}
        ${kpiCard({ label: 'Absent', value: s.absent || 0, icon: 'user-x', tone: 'danger' })}
        ${kpiCard({ label: 'Late', value: s.late || 0, icon: 'clock', tone: 'warning' })}
        ${kpiCard({ label: 'Missing punch', value: s.missing_punch || 0, icon: 'triangle-alert', tone: 'warning' })}`)
      return res
    },
    empty: { icon: 'fingerprint', title: 'No attendance for this day', description: 'Import punches or process attendance for this date.' },
    columns: [
      { key: 'employee', header: 'Employee', render: (r) => html`<span class="bold">${r.employee.full_name}</span><p class="muted text-xs">${r.employee.employee_code}${r.employee.department ? ` · ${r.employee.department}` : ''}</p>` },
      { key: 'status', header: 'Status', render: (r) => html`${statusChip(r.status)} ${flagChips(r.flags)}${r.note ? html`<p class="muted text-xs">${ico('pencil')} ${r.note}</p>` : ''}` },
      { key: 'first_in', header: 'In', render: (r) => html`${hm(r.first_in)}${r.late_minutes ? html`<p class="text-xs text-danger">${r.late_minutes} min late</p>` : ''}` },
      { key: 'last_out', header: 'Out', render: (r) => hm(r.last_out) },
      { key: 'worked_minutes', header: 'Worked', render: (r) => hours(r.worked_minutes) },
      ...(isHR() ? [{ key: 'id', header: '', render: (r) => btn(`Correct ${r.employee.full_name}`, { variant: 'ghost', size: 'sm', icon: 'pencil', iconOnly: true, attrs: `data-fix="${r.id}"` }) }] : []),
    ],
  })
  const load = () => table.load({ resetPage: true })
  $('[data-day]', panel).addEventListener('change', (e) => { f.day = e.target.value; load() })
  $('[data-flag]', panel).addEventListener('change', (e) => { f.flag = e.target.value; load() })
  $('[data-q]', panel).addEventListener('input', debounce((e) => { f.search = e.target.value.trim(); load() }, 300))
  on(panel, 'click', '[data-fix]', (e, b) => correctDialog(table.state.rows.find((r) => String(r.id) === b.dataset.fix), () => table.load()))
}

function correctDialog(r, done) {
  const m = openModal({ title: `Correct attendance: ${r.employee.full_name}`, size: 'sm', description: formatDate(r.day),
    body: html`<form class="stack" novalidate data-fix-form>
      ${field({ label: 'Status', name: 'status', type: 'select', value: r.status, options: Object.entries(DAY_LABELS).map(([value, label]) => ({ value, label })) })}
      <div class="grid-2">${field({ label: 'In', name: 'first_in', type: 'time', value: r.first_in ? r.first_in.slice(0, 5) : '' })}
        ${field({ label: 'Out', name: 'last_out', type: 'time', value: r.last_out ? r.last_out.slice(0, 5) : '' })}</div>
      ${field({ label: 'Reason', name: 'note', type: 'textarea', required: true, value: r.note || '', attrs: 'rows="2"', hint: 'Kept in the audit log. Corrected days are not overwritten by re-processing.' })}</form>`,
    footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Save correction', { icon: 'save', attrs: 'data-go' })}` })
  $('[data-go]', m.el).addEventListener('click', (e) => withBusy(e.currentTarget, async () => {
    const form = $('[data-fix-form]', m.el)
    const v = formData(form)
    if (!v.note || v.note.length < 3) return setFieldErrors(form, { note: 'Give the reason for the correction' })
    try { await api.patch(`/attendance/days/${r.id}`, { status: v.status, first_in: v.first_in || null, last_out: v.last_out || null, note: v.note }); m.close(); toast.success('Attendance corrected'); done() } catch (err) { setFieldErrors(form, { note: err.message }) }
  }))
}

async function calendar(panel) {
  let ym = ymNow()
  render(panel, html`<div class="toolbar mb-4"><label class="field-label" for="cal-month">Month</label><input class="input" type="month" id="cal-month" data-month value="${ym}"></div>
    <div class="split"><section class="card card-pad" data-cal>${skeletonRows(5, 'sk-block')}</section><section class="card card-pad" data-totals></section></div>`)
  const load = async () => {
    try {
      const r = await api.get('/attendance/calendar', { month: ym })
      const [y, m] = ym.split('-').map(Number)
      const days = {}
      for (const h of r.holidays) days[h.day] = { tone: 'primary', label: h.name, title: h.name }
      for (const d of r.days) days[d.day] = { tone: d.flags.includes('late') && d.status === 'present' ? 'warning' : DAY_TONES[d.status],
        label: d.first_in ? `${hm(d.first_in)}${d.last_out ? `–${hm(d.last_out)}` : ''}` : DAY_LABELS[d.status],
        title: `${DAY_LABELS[d.status]}${d.flags.length ? ` (${d.flags.join(', ')})` : ''}` }
      render($('[data-cal]', panel), html`${monthCalendar({ year: y, month: m, days, label: `Attendance ${ym}` })}
        <p class="legend mt-4"><span class="l-success">Present</span><span class="l-warning">Late / half day</span><span class="l-danger">Absent</span>
          <span class="l-info">Leave</span><span class="l-primary">Holiday</span><span class="l-muted">Weekly off</span></p>`)
      const t = r.totals
      render($('[data-totals]', panel), html`<h2 class="card-title mb-4">${r.employee.full_name}</h2><ul class="list-divided">
        ${[['Present', t.present], ['Half days', t.half_day], ['Absent', t.absent], ['On leave', t.leave], ['Late arrivals', t.late], ['Holidays', t.holiday]].map(([k, v]) =>
          html`<li class="list-row justify-between"><span>${k}</span><strong>${v || 0}</strong></li>`)}</ul>`)
    } catch (err) { render($('[data-cal]', panel), emptyState({ icon: 'calendar-days', title: 'Calendar unavailable', description: err.message, compact: true })) }
  }
  $('[data-month]', panel).addEventListener('change', (e) => { ym = e.target.value || ymNow(); load() })
  load()
}

async function overtime(panel) {
  render(panel, html`<div class="toolbar mb-4"><label class="field-label" for="ot-status">Status</label><select class="select" id="ot-status" data-status>
    ${[['pending', 'Pending'], ['approved', 'Approved'], ['rejected', 'Rejected'], ['', 'All']].map(([v, l]) => html`<option value="${v}">${l}</option>`)}</select>
    <input class="input" type="month" aria-label="Month" data-month value="${ymNow()}"></div><div data-list>${skeletonRows(3)}</div>`)
  const list = $('[data-list]', panel)
  const decider = can('approve') || isHR()
  const load = async () => {
    try {
      const rows = await api.get('/attendance/overtime', { status: $('[data-status]', panel).value, month: $('[data-month]', panel).value })
      render(list, rows.length ? html`<div class="card"><ul class="list-divided">${rows.map((o) => html`<li class="list-row wrap">
          <span class="icon-tile tone-warning">${ico('timer')}</span>
          <div class="flex-1 min-w-0"><p class="bold">${o.employee.full_name} · ${o.hours} h</p><p class="muted text-xs">${formatDate(o.day)} · ${o.reason}</p>
            ${o.decision_note ? html`<p class="text-xs">${o.decision_note}</p>` : ''}</div>
          ${statusChip(o.status)}
          ${decider && o.status === 'pending' && o.employee.id !== auth.user.employee_id ? html`<span class="toolbar">
            ${btn('Approve', { size: 'sm', variant: 'success', icon: 'check', attrs: html`data-ot="${o.id}" data-d="approved" aria-label="Approve overtime for ${o.employee.full_name} on ${o.day}"` })}
            ${btn('Reject', { size: 'sm', variant: 'outline', icon: 'x', attrs: html`data-ot="${o.id}" data-d="rejected" aria-label="Reject overtime for ${o.employee.full_name} on ${o.day}"` })}</span>` : ''}</li>`)}</ul></div>`
        : html`<div class="card">${emptyState({ icon: 'timer', title: 'No overtime here', description: 'Time worked beyond the shift appears here for the manager to approve.', compact: true })}</div>`)
    } catch (err) { render(list, alertBox('error', 'Overtime unavailable', err.message)) }
  }
  on(list, 'click', '[data-ot]', async (e, b) => {
    let note = null
    if (b.dataset.d === 'rejected') {
      note = await askNote()
      if (!note) return
    }
    withBusy(b, async () => {
      try { await api.post(`/attendance/overtime/${b.dataset.ot}/decide`, { decision: b.dataset.d, note }); toast.success(b.dataset.d === 'approved' ? 'Overtime approved' : 'Overtime rejected'); load() } catch (err) { toast.error('Not saved', err.message) }
    })
  })
  panel.querySelectorAll('[data-status], [data-month]').forEach((el) => el.addEventListener('change', load))
  load()
}

function askNote() {
  return new Promise((resolve) => {
    let value = null
    const m = openModal({ title: 'Reject overtime', size: 'sm', body: html`<form novalidate data-n>${field({ label: 'Reason', name: 'note', type: 'textarea', required: true, attrs: 'rows="3"' })}</form>`,
      footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Reject', { variant: 'danger', attrs: 'data-go' })}`, onClose: () => resolve(value) })
    $('[data-go]', m.el).addEventListener('click', () => {
      const v = formData($('[data-n]', m.el)).note
      if (!v) return setFieldErrors($('[data-n]', m.el), { note: 'Give a reason' })
      value = v
      m.close()
    })
  })
}

async function patterns(panel) {
  render(panel, html`<div class="toolbar mb-4"><input class="input" type="month" aria-label="Month" data-month value="${ymNow()}"></div><div data-out>${skeletonRows(3)}</div>`)
  const out = $('[data-out]', panel)
  const load = async () => {
    try {
      const r = await api.get('/attendance/anomalies', { month: $('[data-month]', panel).value })
      if (r.note) return render(out, alertBox('info', 'Not enough data', r.note))
      render(out, html`<p class="muted text-sm mb-4">${ico('sparkles')} ${r.analysed} employees analysed with an Isolation Forest model. Patterns are a prompt to talk, not a judgement.</p>
        ${r.items.length ? html`<div class="stack">${r.items.map((i) => html`<article class="card card-pad"><div class="offer-head"><p class="bold">${i.employee.full_name} <span class="muted text-xs mono">${i.employee.employee_code}</span></p>
          <span class="muted text-xs">Unusualness ${i.score}</span></div><ul class="reasons mt-2">${i.reasons.map((x) => html`<li>${x}</li>`)}</ul></article>`)}</div>`
          : html`<div class="card">${emptyState({ icon: 'circle-check', title: 'Nothing unusual', description: 'Attendance patterns look consistent this month.', compact: true })}</div>`}`)
    } catch (err) { render(out, alertBox('error', 'Analysis unavailable', err.message)) }
  }
  $('[data-month]', panel).addEventListener('change', load)
  load()
}
