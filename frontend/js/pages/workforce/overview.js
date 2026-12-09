/** Headcount plan vs actual (4.1) and employees per site (4.4). */
import { api } from '../../api.js'
import { $, formData, html, on, render } from '../../dom.js'
import { alertBox, badge, btn, chart, emptyState, field, openModal, scrollBox, setFieldErrors, skeletonRows, tabs, toast, withBusy } from '../../ui.js'
import { W, can, heading, lookups } from './common.js'

export async function workforcePage(main) {
  render(main, html`${heading('Workforce planning', 'Planned against actual headcount, and where people work.')}<div data-tabs></div>`)
  tabs($('[data-tabs]', main), { tabs: [{ id: 'headcount', label: 'Headcount', icon: 'users' }, { id: 'sites', label: 'Sites', icon: 'map-pin' }],
    onChange: (id, panel) => (id === 'headcount' ? headcount(panel) : sites(panel)) })
}

async function headcount(panel) {
  const year = new Date().getFullYear()
  render(panel, html`<div class="toolbar mb-4"><label class="field-label" for="hc-year">Year</label>
    <select class="select" id="hc-year" data-year>${[year - 1, year, year + 1].map((y) => html`<option value="${y}" ${y === year ? 'selected' : ''}>${y}</option>`)}</select>
    ${can('update') ? btn('Plan headcount', { icon: 'plus', attrs: 'data-plan' }) : ''}</div><div data-body>${skeletonRows(4)}</div>`)
  const body = $('[data-body]', panel)
  let rows = []
  const load = async () => {
    const y = $('[data-year]', panel).value
    try { rows = await api.get(`${W}/headcount`, { year: y }) } catch (err) { return render(body, alertBox('error', err.message)) }
    const planned = rows.filter((r) => r.planned != null)
    const tot = (k) => planned.reduce((a, r) => a + (r[k] || 0), 0)
    render(body, rows.length ? html`<div class="grid-3 mb-6"><div class="card card-pad"><p class="muted text-sm">Planned</p><p class="text-lg bold">${tot('planned')}</p></div>
        <div class="card card-pad"><p class="muted text-sm">Actual (planned lines)</p><p class="text-lg bold">${tot('actual')}</p></div>
        <div class="card card-pad"><p class="muted text-sm">Open positions</p><p class="text-lg bold">${Math.max(0, tot('gap'))}</p></div></div>
      <section class="card mb-6"><div class="card-header"><h2 class="card-title">Plan vs actual</h2></div><div class="card-body" data-chart></div></section>
      <div class="card"><div class="table-scroll" ${scrollBox('Headcount plan')}><table class="table"><caption class="sr-only">Headcount plan</caption><thead><tr><th scope="col">Department</th><th scope="col">Project</th>
        <th scope="col" class="amount">Planned</th><th scope="col" class="amount">Actual</th><th scope="col" class="amount">Gap</th><th scope="col">Note</th>${can('update') ? html`<th scope="col"><span class="sr-only">Actions</span></th>` : ''}</tr></thead>
        <tbody>${rows.map((r) => html`<tr><td class="bold">${r.department.name}</td><td>${r.project?.name || '—'}</td><td class="amount">${r.planned ?? '—'}</td>
          <td class="amount">${r.actual}</td><td class="amount">${r.gap == null ? '—' : r.gap > 0 ? badge(`${r.gap} to hire`, 'warning') : r.gap < 0 ? badge(`${-r.gap} over`, 'danger') : badge('On plan', 'success')}</td>
          <td class="muted text-xs">${r.note}</td>${can('update') ? html`<td>${btn(`Edit plan for ${r.department.name}`, { variant: 'ghost', size: 'sm', icon: 'pencil', iconOnly: true, attrs: `data-edit="${rows.indexOf(r)}"` })}</td>` : ''}</tr>`)}</tbody></table></div></div>`
      : html`<div class="card">${emptyState({ icon: 'users', title: 'No data', description: 'Add a headcount plan to compare with the actual team size.' })}</div>`)
    if (planned.length) chart($('[data-chart]', body), { type: 'bar', title: 'Headcount', labels: planned.map((r) => r.project ? `${r.department.name} / ${r.project.name}` : r.department.name),
      datasets: [{ label: 'Planned', data: planned.map((r) => r.planned) }, { label: 'Actual', data: planned.map((r) => r.actual) }] })
  }
  const planForm = async (r) => {
    const lk = await lookups()
    const m = openModal({ title: r ? `Plan: ${r.department.name}` : 'Plan headcount', size: 'sm', body: html`<form class="stack" novalidate data-f>
      ${field({ label: 'Department', name: 'department_id', type: 'select', value: r?.department.id ?? '', options: lk.departments.map((d) => ({ value: d.id, label: d.name })) })}
      ${field({ label: 'Project (optional)', name: 'project_id', type: 'select', value: r?.project?.id ?? '', options: [{ value: '', label: 'Whole department' }, ...lk.projects.map((p) => ({ value: p.id, label: p.name }))] })}
      ${field({ label: 'Planned headcount', name: 'planned', type: 'number', value: r?.planned ?? '', required: true, attrs: 'min="0"' })}
      ${field({ label: 'Note', name: 'note', value: r?.note === 'No plan' ? '' : r?.note || '' })}</form>`,
      footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Save', { icon: 'save', attrs: 'data-go' })}` })
    $('[data-go]', m.el).addEventListener('click', (e) => withBusy(e.currentTarget, async () => {
      const form = $('[data-f]', m.el)
      const v = formData(form)
      if (v.planned === '') return setFieldErrors(form, { planned: 'Enter the planned headcount' })
      try { await api.put(`${W}/headcount`, { year: Number($('[data-year]', panel).value), department_id: Number(v.department_id), project_id: v.project_id ? Number(v.project_id) : null, planned: Number(v.planned), note: v.note || '' }); m.close(); toast.success('Plan saved'); load() } catch (err) { setFieldErrors(form, { planned: err.message }) }
    }))
  }
  $('[data-year]', panel).addEventListener('change', load)
  $('[data-plan]', panel)?.addEventListener('click', () => planForm(null))
  on(body, 'click', '[data-edit]', (e, b) => planForm(rows[Number(b.dataset.edit)]))
  load()
}

async function sites(panel) {
  render(panel, skeletonRows(4))
  let rows
  try { rows = await api.get(`${W}/sites`) } catch (err) { return render(panel, alertBox('error', err.message)) }
  render(panel, html`<div class="split"><section class="card"><div class="card-header"><h2 class="card-title">Employees per site</h2></div><div class="card-body" data-chart></div></section>
    <section class="card"><div class="card-body"><ul class="list-divided">${rows.map((r) => html`<li class="list-row justify-between wrap"><span><span class="bold">${r.site.name}</span>
      <span class="block muted text-xs">${r.site.city || ''}</span></span><span class="text-sm">${r.total} people${r.billable || r.bench ? html` · ${r.billable} billable · ${r.bench} bench` : ''}</span></li>`)}</ul></div></section></div>`)
  chart($('[data-chart]', panel), { type: 'doughnut', title: 'Employees per site', labels: rows.map((r) => r.site.name), datasets: [{ label: 'Employees', data: rows.map((r) => r.total) }] })
}
