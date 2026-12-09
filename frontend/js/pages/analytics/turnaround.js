/** Turnaround time (5.2): hiring, onboarding, approvals and grievances against the targets set by HR. */
import { api } from '../../api.js'
import { $, formData, html, on, render } from '../../dom.js'
import { alertBox, animateCounters, badge, btn, chart, field, kpiCard, openModal, setFieldErrors, simpleTable, toast, withBusy } from '../../ui.js'
import { A, analyticsPage, can, chartCard, tableCard } from './common.js'

export async function turnaroundPage(main) {
  await analyticsPage(main, { title: 'Turnaround', desc: 'How long hiring, onboarding, approvals and grievances take, in calendar days.', path: '#/analytics/turnaround', section: 'turnaround',
    actions: can('update') ? btn('Set targets', { variant: 'outline', icon: 'target', attrs: 'data-targets' }) : '', fetch: (p) => api.get(`${A}/turnaround`, p), draw,
    bind: (page) => on(page.root, 'click', '[data-targets]', (e, b) => targets(b, () => page.reload())) })
}

const days = (v) => (v == null ? '—' : `${v} days`)

function draw(body, d) {
  const tone = (p) => (p.average == null ? 'primary' : p.average <= p.target ? 'success' : 'danger')
  const icons = { hiring: 'user-search', requisition: 'briefcase-business', onboarding: 'user-plus', approvals: 'square-check', grievances: 'heart-handshake' }
  render(body, html`<div class="kpi-grid stagger">${d.processes.map((p) => kpiCard({ label: p.label, value: p.average, format: 'days', icon: icons[p.key], tone: tone(p), hint: `target ${p.target} · ${p.closed} finished` }))}</div>
    <div class="chart-grid">${chartCard('target', 'Average against target', 'Finished in this period')}${d.stages.length ? chartCard('stages', 'Days in each hiring stage', 'Average before the candidate moves on') : ''}
      ${chartCard('trend', 'Average by month', 'Month in which the case was finished', { wide: true })}</div>
    ${tableCard('Against target', 'Median and 90% show the spread: 90% of cases were finished within that time.', simpleTable({ caption: 'Turnaround against target', rows: d.processes, columns: [
      { header: 'Process', render: (p) => html`<span class="bold">${p.label}</span>${p.note ? html`<p class="muted text-xs">${p.note}</p>` : ''}` }, { header: 'Target', amount: true, render: (p) => days(p.target) }, { header: 'Finished', key: 'closed', amount: true },
      { header: 'Average', amount: true, render: (p) => (p.average == null ? '—' : badge(days(p.average), p.average <= p.target ? 'success' : 'danger')) }, { header: 'Median', amount: true, render: (p) => days(p.median) }, { header: '90% within', amount: true, render: (p) => days(p.p90) },
      { header: 'On target', amount: true, render: (p) => (p.within_target == null ? '—' : `${p.within_target}%`) }, { header: 'Open', key: 'open', amount: true }, { header: 'Overdue', amount: true, render: (p) => (p.overdue ? badge(p.overdue, 'danger') : '0') }] }))}
    <div class="chart-grid">${d.processes.filter((p) => p.groups.length || p.overdue_items.length).map((p) => html`<section class="card"><div class="card-header"><div><h2 class="card-title">${p.label}</h2><p class="card-desc">${p.open} open${p.oldest ? `, oldest ${p.oldest} days` : ''}</p></div></div>
      ${simpleTable({ caption: `${p.label} by group`, rows: p.groups, empty: 'Nothing finished in this period.', columns: [{ header: p.key === 'approvals' ? 'Workflow' : p.key === 'grievances' ? 'Priority' : 'Department', key: 'name' }, { header: 'Finished', key: 'closed', amount: true },
        { header: 'Average', amount: true, render: (g) => days(g.average) }, { header: 'On target', amount: true, render: (g) => `${g.within_target}%` }] })}
      ${p.overdue_items.length ? html`<div class="card-body"><p class="field-label mb-4">Overdue</p><ul class="reasons">${p.overdue_items.map((o) => html`<li>${o.ref} (${o.group}): ${o.days} days</li>`)}</ul></div>` : ''}</section>`)}</div>`)
  animateCounters(body)
  const el = (id) => $(`[data-chart="${id}"]`, body)
  const done = d.processes.filter((p) => p.average != null)
  chart(el('target'), { title: 'Average against target', horizontal: true, format: 'days', labels: done.map((p) => p.label), showData: true, datasets: [{ label: 'Average', data: done.map((p) => p.average), color: 1 }, { label: 'Target', data: done.map((p) => p.target), tone: 'muted' }] })
  if (d.stages.length) chart(el('stages'), { title: 'Days in each hiring stage', format: 'days', labels: d.stages.map((s) => s.stage), showData: true, datasets: [{ label: 'Days', data: d.stages.map((s) => s.days), color: 1 }] })
  chart(el('trend'), { type: 'line', title: 'Average by month', format: 'days', labels: d.labels, showData: true, datasets: d.processes.map((p, i) => ({ label: p.label, data: p.trend, color: i + 1, fill: false, spanGaps: true })) })
}

async function targets(button, done) {
  let s
  await withBusy(button, async () => { try { s = await api.get('/settings/analytics') } catch (err) { toast.error('Not available', err.message) } })
  if (!s) return
  const m = openModal({ title: 'Turnaround targets', size: 'sm', description: 'In calendar days. Everyone who sees this screen sees the targets.', body: html`<form class="stack" novalidate data-f>
    ${Object.entries(s.processes).map(([k, label]) => field({ label, name: k, type: 'number', value: s.settings.targets[k], required: true, attrs: 'min="0.5" max="365" step="0.5"' }))}<div data-error></div></form>`,
    footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Save targets', { icon: 'save', attrs: 'data-go' })}` })
  $('[data-go]', m.el).addEventListener('click', (e) => withBusy(e.currentTarget, async () => {
    const f = $('[data-f]', m.el)
    const v = formData(f)
    const bad = Object.fromEntries(Object.keys(s.processes).filter((k) => !(Number(v[k]) >= 0.5)).map((k) => [k, 'Enter at least half a day']))
    setFieldErrors(f, bad)
    if (Object.keys(bad).length) return
    try {
      await api.put('/settings/analytics', { targets: Object.fromEntries(Object.keys(s.processes).map((k) => [k, Number(v[k])])) })
      m.close()
      toast.success('Targets saved')
      done()
    } catch (err) { render($('[data-error]', m.el), alertBox('error', 'Not saved', err.message)) }
  }))
}
