/** Movement tracking (4.5) and billable / bench tracking (4.7). */
import { api } from '../../api.js'
import { $, formData, html, render } from '../../dom.js'
import { formatDate } from '../../format.js'
import { alertBox, badge, btn, DataTable, field, kpiCard, openDrawer, setFieldErrors, skeletonRows, tabs, toast, withBusy } from '../../ui.js'
import { choosePerson } from '../people.js'
import { W, can, heading, isoToday, lookups } from './common.js'

const BILL = { billable: ['Billable', 'success'], bench: ['Bench', 'warning'], non_billable: ['Non-billable', 'secondary'] }

export async function movementsPage(main) {
  render(main, html`${heading('Movements & bench', 'Transfers between sites and projects, and who is billable or on the bench.', '', '#/workforce-planning/movements')}<div data-tabs></div>`)
  tabs($('[data-tabs]', main), { tabs: [{ id: 'moves', label: 'Movements', icon: 'arrow-left-right' }, { id: 'bench', label: 'Billable & bench', icon: 'briefcase' }],
    onChange: (id, panel) => (id === 'moves' ? moves(panel) : bench(panel)) })
}

async function moves(panel) {
  render(panel, html`${can('update') ? html`<div class="toolbar mb-4">${btn('Transfer employee', { icon: 'arrow-left-right', attrs: 'data-new' })}</div>` : ''}<div data-t></div>`)
  const table = new DataTable($('[data-t]', panel), { caption: 'Movement history', pageSize: 20, searchable: 'Name or code…', fetch: (p) => api.get(`${W}/movements`, p),
    empty: { icon: 'arrow-left-right', title: 'No movements yet', description: 'Transfers appear here with their history.' },
    columns: [{ key: 'name', header: 'Employee', render: (m) => html`<span class="bold">${m.employee.full_name}</span><p class="muted text-xs">${m.employee.employee_code}</p>` },
      { key: 'effective_date', header: 'Effective', render: (m) => formatDate(m.effective_date) },
      { key: 'site', header: 'Site', render: (m) => (m.from_site?.id !== m.to_site?.id ? `${m.from_site?.name || '—'} → ${m.to_site?.name || '—'}` : html`<span class="muted">${m.to_site?.name || '—'}</span>`) },
      { key: 'project', header: 'Project', render: (m) => (m.from_project?.id !== m.to_project?.id ? `${m.from_project?.name || '—'} → ${m.to_project?.name || '—'}` : html`<span class="muted">${m.to_project?.name || '—'}</span>`) },
      { key: 'reason', header: 'Reason' }] })
  $('[data-new]', panel)?.addEventListener('click', async () => {
    const [who, lk] = await Promise.all([choosePerson(), lookups()])
    const d = openDrawer({ title: 'Transfer employee', description: 'Updates the employee record (audited) and keeps the history.', body: html`<form id="mv-form" class="stack" novalidate>
      ${field({ label: 'Employee', name: 'employee_id', type: 'select', options: who.options })}
      ${field({ label: 'New site', name: 'to_site_id', type: 'select', options: [{ value: '', label: 'No change' }, ...lk.sites.map((s) => ({ value: s.id, label: s.name }))] })}
      ${field({ label: 'New project', name: 'to_project_id', type: 'select', options: [{ value: '', label: 'No change' }, ...lk.projects.map((p) => ({ value: p.id, label: p.name }))] })}
      ${field({ label: 'Effective date', name: 'effective_date', type: 'date', value: isoToday(), required: true })}
      ${field({ label: 'Reason', name: 'reason', type: 'textarea', attrs: 'rows="2"' })}<div data-error></div></form>`,
      footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Transfer', { type: 'submit', icon: 'check', attrs: 'form="mv-form"' })}` })
    const form = $('#mv-form', d.body)
    who.bind($('[name=employee_id]', form))
    form.addEventListener('submit', (e) => {
      e.preventDefault()
      const v = formData(form)
      if (!v.to_site_id && !v.to_project_id) return setFieldErrors(form, { to_site_id: 'Choose a new site or project' })
      withBusy($('button[type=submit]', d.el), async () => {
        try { await api.post(`${W}/movements`, { employee_id: Number(v.employee_id), to_site_id: v.to_site_id ? Number(v.to_site_id) : null, to_project_id: v.to_project_id ? Number(v.to_project_id) : null, effective_date: v.effective_date, reason: v.reason || '' }); d.close(); toast.success('Employee transferred'); table.load() } catch (err) { render($('[data-error]', form), alertBox('error', 'Not transferred', err.message)) }
      })
    })
  })
}

async function bench(panel) {
  render(panel, html`<div class="grid-4 stagger mb-6" data-kpis>${skeletonRows(1, 'sk-block')}</div>
    <div class="toolbar mb-4"><label class="sr-only" for="b-status">Status</label><select class="select" id="b-status" data-status><option value="">Everyone</option>
      ${Object.entries(BILL).map(([v, [l]]) => html`<option value="${v}">${l}</option>`)}</select>${can('update') ? btn('Change status', { icon: 'pencil', attrs: 'data-new' }) : ''}</div><div data-t></div>`)
  const table = new DataTable($('[data-t]', panel), { caption: 'Billability', pageSize: 20, searchable: 'Name or code…', fetch: async (p) => {
    const r = await api.get(`${W}/billability`, { ...p, status: $('[data-status]', panel).value })
    render($('[data-kpis]', panel), html`${kpiCard({ label: 'Billable', value: r.summary.billable, icon: 'briefcase', tone: 'success' })}${kpiCard({ label: 'On bench', value: r.summary.bench, icon: 'clock', tone: 'warning' })}
      ${kpiCard({ label: 'Non-billable', value: r.summary.non_billable, icon: 'users', tone: 'info' })}${kpiCard({ label: 'Average bench days', value: r.avg_bench_days, format: 'decimal', icon: 'calendar-days' })}`)
    return r
  },
    columns: [{ key: 'name', header: 'Employee', render: (r) => html`<span class="bold">${r.employee.full_name}</span><p class="muted text-xs">${r.employee.employee_code}</p>` },
      { key: 'status', header: 'Status', render: (r) => badge(...BILL[r.status], { dot: true }) }, { key: 'project', header: 'Project', render: (r) => r.project?.name || '—' },
      { key: 'start_date', header: 'Since', render: (r) => formatDate(r.start_date) }, { key: 'days', header: 'Days' }] })
  $('[data-status]', panel).addEventListener('change', () => table.load({ resetPage: true }))
  $('[data-new]', panel)?.addEventListener('click', async () => {
    const [who, lk] = await Promise.all([choosePerson(), lookups()])
    const d = openDrawer({ title: 'Change billable status', description: 'Closes the current status the day before.', body: html`<form id="bill-form" class="stack" novalidate>
      ${field({ label: 'Employee', name: 'employee_id', type: 'select', options: who.options })}
      ${field({ label: 'Status', name: 'status', type: 'select', options: Object.entries(BILL).map(([value, [label]]) => ({ value, label })) })}
      ${field({ label: 'Client project (billable)', name: 'project_id', type: 'select', options: [{ value: '', label: 'None' }, ...lk.projects.map((p) => ({ value: p.id, label: p.name }))] })}
      ${field({ label: 'From', name: 'start_date', type: 'date', value: isoToday(), required: true })}${field({ label: 'Note', name: 'note' })}<div data-error></div></form>`,
      footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Save', { type: 'submit', icon: 'save', attrs: 'form="bill-form"' })}` })
    const form = $('#bill-form', d.body)
    who.bind($('[name=employee_id]', form))
    form.addEventListener('submit', (e) => {
      e.preventDefault()
      const v = formData(form)
      withBusy($('button[type=submit]', d.el), async () => {
        try { await api.post(`${W}/billability`, { employee_id: Number(v.employee_id), status: v.status, project_id: v.project_id ? Number(v.project_id) : null, start_date: v.start_date, note: v.note || '' }); d.close(); toast.success('Status saved'); table.load() } catch (err) { render($('[data-error]', form), alertBox('error', 'Not saved', err.message)) }
      })
    })
  })
}
