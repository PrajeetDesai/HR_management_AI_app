/** Utilization monitoring (4.6) and analysis (5.4): billable vs bench by month, department and project, with alerts. */
import { api } from '../../api.js'
import { $, html, render } from '../../dom.js'
import { formatDate } from '../../format.js'
import { animateCounters, badge, chart, emptyState, kpiCard, simpleTable } from '../../ui.js'
import { A, analyticsPage, chartCard, tableCard } from './common.js'
import { alertList } from './overview.js'

export function utilizationPage(main) {
  return analyticsPage(main, { title: 'Utilization', desc: 'Billable and bench time by project and department, from the billability records in Workforce planning.', path: '#/analytics/utilization', section: 'utilization',
    fetch: (p) => api.get(`${A}/utilization`, p), draw })
}

const pct = (v) => (v == null ? '—' : `${v}%`)

function draw(body, d) {
  const low = d.settings.low_percent
  const tone = (v) => (v == null ? 'secondary' : v < low ? 'danger' : 'success')
  const columns = (first) => [{ header: first, render: (r) => html`<span class="bold">${r.name}</span>` }, { header: 'People', key: 'people', amount: true },
    { header: 'Billable', amount: true, render: (r) => badge(pct(r.billable_pct), tone(r.billable_pct)) }, { header: 'Bench', amount: true, render: (r) => pct(r.bench_pct) },
    { header: 'Billable days', amount: true, render: (r) => r.billable.toLocaleString('en-IN') }, { header: 'Bench days', amount: true, render: (r) => r.bench.toLocaleString('en-IN') }]
  render(body, html`<div class="kpi-grid stagger">
      ${kpiCard({ label: 'Utilization', value: d.total.billable_pct, format: 'percent1', icon: 'gauge', tone: d.total.billable_pct != null && d.total.billable_pct < low ? 'danger' : 'success', hint: `in this period, target ${low}%` })}
      ${kpiCard({ label: 'Billable now', value: d.now.billable, icon: 'briefcase-business', tone: 'info', hint: `of ${d.now.people} people` })}
      ${kpiCard({ label: 'On the bench now', value: d.now.bench, icon: 'timer', tone: 'warning', hint: `${d.avg_bench_days} days on average` })}
      ${kpiCard({ label: 'Non-billable now', value: d.now.non_billable, icon: 'building-2', hint: 'internal roles' })}
      ${kpiCard({ label: 'Not tracked', value: d.now.not_tracked, icon: 'circle-dashed', hint: 'no billability record', href: '#/workforce-planning/movements' })}
      ${kpiCard({ label: 'Alerts', value: d.alert_count, icon: 'triangle-alert', tone: d.alert_count ? 'danger' : 'success', hint: d.alert_month ? `for ${d.alert_month}` : '' })}</div>
    <div class="split mb-6"><div class="min-w-0">${chartCard('trend', 'Utilization by month', 'Billable share of billable and bench days. Non-billable roles are not counted')}</div>
      <section class="card"><div class="card-header"><h2 class="card-title">Low-utilization alerts</h2></div><div class="card-body" data-alerts>${d.alerts.length ? html`${alertList(d.alerts.slice(0, 8))}${d.alert_count > 8 ? html`<p class="muted text-xs mt-2">and ${d.alert_count - 8} more</p>` : ''}` : emptyState({ icon: 'circle-check', title: 'No alerts', description: 'Every department is on target and nobody has been on the bench for long.', compact: true })}</div></section></div>
    <div class="chart-grid">${chartCard('dept', 'By department', 'Person-days, billable against bench')}${chartCard('proj', 'By project', 'Bench time counts for the assigned project')}
      ${d.departments.length > 1 ? chartCard('depts', 'Department trends', '', { wide: true }) : ''}</div>
    ${tableCard('Departments', '', simpleTable({ caption: 'Utilization by department', rows: d.departments, columns: columns('Department'), empty: 'No billability records in this selection.' }))}
    ${tableCard('Projects', '', simpleTable({ caption: 'Utilization by project', rows: d.projects, columns: columns('Project'), empty: 'No billability records in this selection.' }))}
    ${tableCard('On the bench now', `Alert after ${d.settings.bench_days} days.${d.bench_total > d.bench.length ? ` The ${d.bench.length} longest of ${d.bench_total}; everyone is in Workforce planning, Movements & bench.` : ''}`, simpleTable({ caption: 'On the bench now', rows: d.bench, empty: 'Nobody is on the bench.', columns: [
      { header: 'Employee', render: (b) => html`<a class="bold" href="#/employees/${b.id}">${b.name}</a> <span class="muted text-xs mono">${b.code}</span>` }, { header: 'Department', key: 'department' }, { header: 'Project', render: (b) => b.project || '—' },
      { header: 'Since', render: (b) => formatDate(b.since) }, { header: 'Days', amount: true, render: (b) => badge(b.days, b.days >= d.settings.bench_days ? 'warning' : 'secondary') }] }))}`)
  animateCounters(body)
  const el = (id) => $(`[data-chart="${id}"]`, body)
  const labels = d.trend.map((t) => t.label)
  chart(el('trend'), { type: 'line', title: 'Utilization by month', format: 'percent1', max: 100, labels, showData: true, datasets: [{ label: 'Billable', data: d.trend.map((t) => t.billable_pct), color: 2 },
    { label: 'Target', data: labels.map(() => low), color: 3, dash: true, pointRadius: 0 }] })
  const bars = (id, title, rows) => chart(el(id), { title, horizontal: true, stacked: true, labels: rows.map((r) => r.name), showData: true, datasets: [{ label: 'Billable', data: rows.map((r) => r.billable), color: 2 }, { label: 'Bench', data: rows.map((r) => r.bench), color: 3 }] })
  bars('dept', 'Person-days by department', d.departments)
  bars('proj', 'Person-days by project', d.projects.slice(0, 10))
  if (d.departments.length > 1) {
    chart(el('depts'), { type: 'line', title: 'Department trends', format: 'percent1', max: 100, labels, showData: true,
      datasets: d.departments.slice(0, 5).map((x, i) => ({ label: x.name, data: x.trend, color: i + 1, fill: false })) })
  }
}
