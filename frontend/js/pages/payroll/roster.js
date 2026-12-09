/** Roster (3.4): shifts and shift assignment. */
import { api } from '../../api.js'
import { $, formData, html, on, render } from '../../dom.js'
import { alertBox, badge, btn, checkboxGroup, checkedValues, DataTable, field, openDrawer, setFieldErrors, skeletonRows, toast, withBusy } from '../../ui.js'
import { choosePeople } from '../people.js'
import { heading, hm, isoDate } from './common.js'

const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']

export async function rosterPage(main) {
  render(main, html`${heading('Roster', 'Shifts, grace time, weekly offs and who works which shift.', html`${btn('Assign shift', { variant: 'outline', icon: 'users', attrs: 'data-assign' })}
    ${btn('New shift', { icon: 'plus', attrs: 'data-new' })}`, '#/attendance-payroll/roster')}
    <section class="card mb-6"><div class="card-header"><h2 class="card-title">Shifts</h2></div><div class="card-body" data-shifts>${skeletonRows(2)}</div></section>
    <div data-roster></div>`)
  let shifts = []
  const loadShifts = async () => {
    try {
      shifts = await api.get('/attendance/shifts')
      render($('[data-shifts]', main), html`<ul class="list-divided">${shifts.map((s) => html`<li class="list-row wrap">
        <div class="flex-1 min-w-0"><p class="bold">${s.name} <span class="mono">${s.code}</span> ${s.is_default ? badge('Default', 'info') : ''}</p>
          <p class="muted text-xs">${hm(s.start_time)}–${hm(s.end_time)} · ${s.grace_minutes} min grace · half day under ${s.half_day_minutes / 60} h · off: ${s.weekly_offs.map((d) => DAYS[d]).join(', ') || 'none'}</p></div>
        <span class="muted text-sm">${s.assigned} assigned</span>${btn(`Edit ${s.name}`, { variant: 'ghost', size: 'sm', icon: 'pencil', iconOnly: true, attrs: `data-edit="${s.id}"` })}</li>`)}</ul>`)
    } catch (err) { render($('[data-shifts]', main), alertBox('error', err.message)) }
  }
  const table = new DataTable($('[data-roster]', main), { caption: 'Roster', pageSize: 20, searchable: 'Name or code…', fetch: (p) => api.get('/attendance/roster', p),
    columns: [{ key: 'name', header: 'Employee', render: (r) => html`<span class="bold">${r.employee.full_name}</span><p class="muted text-xs">${r.employee.employee_code}</p>` },
      { key: 'shift', header: 'Current shift', render: (r) => r.shift.name }] })
  const loadRoster = () => table.load()
  on(main, 'click', '[data-new]', () => shiftForm(null, () => { loadShifts(); loadRoster() }))
  on(main, 'click', '[data-edit]', (e, b) => shiftForm(shifts.find((s) => String(s.id) === b.dataset.edit), loadShifts))
  on(main, 'click', '[data-assign]', () => assignForm(shifts, () => { loadShifts(); loadRoster() }))
  await loadShifts()
}

function shiftForm(s, done) {
  const d = openDrawer({ title: s ? `Edit ${s.name}` : 'New shift', body: html`<form id="shift-form" class="stack" novalidate>
    <div class="grid-2">${field({ label: 'Name', name: 'name', value: s?.name, required: true })}${field({ label: 'Code', name: 'code', value: s?.code, required: true })}
      ${field({ label: 'Start', name: 'start_time', type: 'time', value: s ? hm(s.start_time) : '09:30', required: true })}
      ${field({ label: 'End', name: 'end_time', type: 'time', value: s ? hm(s.end_time) : '18:30', required: true })}
      ${field({ label: 'Grace (minutes)', name: 'grace_minutes', type: 'number', value: s?.grace_minutes ?? 10, attrs: 'min="0" max="120"' })}
      ${field({ label: 'Half day if worked under (minutes)', name: 'half_day_minutes', type: 'number', value: s?.half_day_minutes ?? 240, attrs: 'min="30" max="720"' })}</div>
    ${checkboxGroup({ name: 'weekly_offs', legend: 'Weekly offs', columns: 2, options: DAYS.map((label, value) => ({ value, label, checked: (s?.weekly_offs ?? [6]).includes(value) })) })}
    <label class="check-inline"><input type="checkbox" class="checkbox" name="is_default" ${s?.is_default ? 'checked' : ''}> Default shift (for employees without an assignment)</label>
    <div data-error></div></form>`,
    footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Save shift', { type: 'submit', icon: 'save', attrs: 'form="shift-form"' })}` })
  const form = $('#shift-form', d.body)
  form.addEventListener('submit', (e) => {
    e.preventDefault()
    const v = formData(form)
    if (!v.name || !v.code) return setFieldErrors(form, { name: v.name ? '' : 'Enter a name', code: v.code ? '' : 'Enter a code' })
    const body = { name: v.name, code: v.code, start_time: v.start_time, end_time: v.end_time, grace_minutes: Number(v.grace_minutes || 0),
      half_day_minutes: Number(v.half_day_minutes || 240), weekly_offs: checkedValues(form, 'weekly_offs').map(Number), is_default: form.elements.is_default.checked }
    withBusy($('button[type=submit]', d.el), async () => {
      try { s ? await api.put(`/attendance/shifts/${s.id}`, body) : await api.post('/attendance/shifts', body); d.close(); toast.success('Shift saved'); done() } catch (err) {
        setFieldErrors(form, err.fields)
        render($('[data-error]', form), alertBox('error', 'Not saved', err.message))
      }
    })
  })
}

function assignForm(shifts, done) {
  const d = openDrawer({ title: 'Assign shift', description: 'The previous assignment of each employee ends the day before.', body: html`<form id="assign-form" class="stack" novalidate>
    ${field({ label: 'Shift', name: 'shift_id', type: 'select', options: shifts.map((s) => ({ value: s.id, label: `${s.name} (${hm(s.start_time)}–${hm(s.end_time)})` })) })}
    ${field({ label: 'From', name: 'start_date', type: 'date', value: isoDate(new Date()), required: true })}
    <div data-people></div>
    <div data-error></div></form>`,
    footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Assign', { type: 'submit', icon: 'check', attrs: 'form="assign-form"' })}` })
  const form = $('#assign-form', d.body)
  const people = choosePeople($('[data-people]', form), { name: 'employees', legend: 'Employees', hint: (p) => `${p.employee_code} · now ${p.shift}`,
    load: async (search) => { const r = await api.get('/attendance/roster', { search, page_size: 100 }); return { total: r.total, items: r.items.map((x) => ({ ...x.employee, shift: x.shift.name })) } } })
  form.addEventListener('submit', (e) => {
    e.preventDefault()
    const v = formData(form)
    const ids = people.values()
    if (!ids.length) return setFieldErrors(form, { employees: 'Choose at least one employee' })
    withBusy($('button[type=submit]', d.el), async () => {
      try { const r = await api.post('/attendance/shifts/assign', { shift_id: Number(v.shift_id), start_date: v.start_date, employee_ids: ids }); d.close(); toast.success('Shift assigned', r.detail); done() } catch (err) {
        render($('[data-error]', form), alertBox('error', 'Not assigned', err.message))
      }
    })
  })
}
