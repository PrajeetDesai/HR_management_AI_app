/** Analytics dashboard: KPI cards and the main charts for the chosen department, site and period. */
import { api } from '../../api.js'
import { $, html, render } from '../../dom.js'
import { animateCounters, badge, chart, emptyState, ico, kpiCard, riskBadge, simpleTable } from '../../ui.js'
import { A, analyticsPage, chartCard, seesAttrition, seesCosts, tableCard } from './common.js'

export function overviewPage(main) {
  return analyticsPage(main, { title: 'Analytics', desc: 'People, attrition, utilization, cost and turnaround at a glance.', path: '#/analytics', section: 'all', skeletons: 4,
    fetch: (p) => api.get(`${A}/overview`, p), draw })
}

export function kpiCards(k, { short = false } = {}) {
  return html`${short ? '' : kpiCard({ label: 'Headcount', value: k.headcount, icon: 'users', delta: k.headcount_change, hint: `${k.joined} joined, ${k.exits} left`, href: '#/analytics/forecast' })}
    ${kpiCard({ label: 'Attrition', value: k.attrition_rate, format: 'percent1', icon: 'user-x', tone: 'warning', hint: 'yearly rate', href: seesAttrition() ? '#/analytics/attrition' : '#/analytics' })}
    ${kpiCard({ label: 'Utilization', value: k.utilization, format: 'percent1', icon: 'gauge', tone: 'info', delta: k.utilization_change, deltaUnit: ' pts', hint: k.utilization_month, href: '#/analytics/utilization' })}
    ${'cost' in k && seesCosts() ? kpiCard({ label: 'Payroll cost', value: k.cost, format: 'inr', icon: 'indian-rupee', delta: k.cost_change, invert: true, hint: k.cost_month || 'no final payroll', href: '#/analytics/costs' }) : ''}
    ${kpiCard({ label: 'Time to hire', value: k.time_to_hire, format: 'days', icon: 'hourglass', tone: k.time_to_hire > k.time_to_hire_target ? 'danger' : 'success', hint: `target ${k.time_to_hire_target} days`, href: '#/analytics/turnaround' })}
    ${'high_risk' in k ? kpiCard({ label: 'High attrition risk', value: k.scored ? k.high_risk : null, icon: 'triangle-alert', tone: 'danger', hint: k.scored ? `of ${k.scored} scored` : 'model not ready', href: '#/analytics/attrition' }) : ''}`
}

/** Actual headcount, then the forecast as a dashed line with its 80% interval. */
export function headcountForecastChart(el, f) {
  const n = f.history.length
  const pad = Array(Math.max(0, n - 1)).fill(null)
  const last = f.history[n - 1].headcount
  chart(el, { type: 'line', title: 'Headcount and forecast', showData: true, labels: [...f.history, ...f.forecast].map((r) => r.label), datasets: [
    { label: 'Headcount', data: [...f.history.map((r) => r.headcount), ...f.forecast.map(() => null)], color: 1, fill: false },
    { label: 'Forecast', data: [...pad, last, ...f.forecast.map((r) => r.headcount)], color: 1, dash: true },
    { label: 'High (80%)', data: [...pad, last, ...f.forecast.map((r) => r.high)], color: 1, band: true, noLegend: true },
    { label: 'Low (80%)', data: [...pad, last, ...f.forecast.map((r) => r.low)], color: 1, band: true, fill: false, noLegend: true }] })
}

function draw(body, d) {
  const risk = d.attrition
  render(body, html`<div class="kpi-grid stagger">${kpiCards(d.kpis)}</div>
    <div class="chart-grid">
      ${chartCard('headcount', d.forecast.status === 'ok' ? 'Headcount and forecast' : 'Headcount', d.forecast.status === 'ok' ? `Forecast for 6 months: about ${d.forecast.summary.hires} hires needed` : 'Closing headcount by month', { wide: true, link: '#/analytics/forecast' })}
      ${chartCard('moves', 'Joiners and exits')}
      ${chartCard('util', 'Utilization', `Billable share of billable and bench days. Target ${d.utilization.target}%`, { link: '#/analytics/utilization' })}
      ${d.costs ? chartCard('cost', 'Payroll cost', d.costs.draft_months.length ? `Draft payroll is left out: ${d.costs.draft_months.join(', ')}` : 'Reviewed and locked payroll', { link: '#/analytics/costs' }) : ''}
      ${chartCard('tat', 'Turnaround against target', 'Average days, finished in this period', { link: '#/analytics/turnaround' })}
    </div>
    <div class="split"><div class="min-w-0">${tableCard('Departments', 'Headcount at the end of the period and yearly attrition.', simpleTable({ caption: 'Departments', rows: d.departments, empty: 'No employees in this selection.', columns: [
      { header: 'Department', render: (r) => html`<span class="bold">${r.name}</span>` }, { header: 'Headcount', key: 'headcount', amount: true }, { header: 'Joined', key: 'joined', amount: true },
      { header: 'Exits', key: 'exits', amount: true }, { header: 'Attrition', amount: true, render: (r) => (r.attrition_rate == null ? '—' : `${r.attrition_rate}%`) }] }))}</div>
    <div class="stack">${risk ? html`<section class="card"><div class="card-header"><div><h2 class="card-title">Attrition risk</h2><p class="card-desc">${risk.scored} employees scored</p></div><a class="text-sm bold" href="#/analytics/attrition">Details</a></div>
        <div class="card-body">${risk.scored ? html`<ul class="stack-sm">${['high', 'medium', 'low'].map((b) => html`<li class="flex justify-between items-center">${riskBadge(b)}<strong>${risk[b]}</strong></li>`)}</ul>` : html`<p class="muted">The model is not ready yet.</p>`}</div></section>` : ''}
      <section class="card"><div class="card-header"><h2 class="card-title">Utilization alerts</h2>${d.utilization.alert_count ? badge(d.utilization.alert_count, 'warning') : ''}</div>
        <div class="card-body">${d.utilization.alerts.length ? alertList(d.utilization.alerts) : emptyState({ icon: 'circle-check', title: 'No alerts', description: 'Utilization is on target.', compact: true })}</div></section></div></div>`)
  animateCounters(body)
  const el = (id) => $(`[data-chart="${id}"]`, body)
  if (d.forecast.status === 'ok') headcountForecastChart(el('headcount'), d.forecast)
  else chart(el('headcount'), { type: 'line', title: 'Headcount', labels: d.labels, datasets: [{ label: 'Headcount', data: d.people.headcount }], showData: true })
  chart(el('moves'), { title: 'Joiners and exits', labels: d.labels, datasets: [{ label: 'Joined', data: d.people.joined, color: 2 }, { label: 'Left', data: d.people.exits, color: 4 }], showData: true })
  chart(el('util'), { type: 'line', title: 'Utilization', format: 'percent1', max: 100, labels: d.labels, showData: true,
    datasets: [{ label: 'Billable', data: d.utilization.billable, color: 2 }, { label: 'Target', data: d.labels.map(() => d.utilization.target), color: 3, dash: true, pointRadius: 0 }] })
  if (d.costs) chart(el('cost'), { title: 'Payroll cost', format: 'inr', labels: d.labels, datasets: [{ label: 'Employer cost', data: d.costs.total, color: 1 }], showData: true })
  const tat = d.turnaround.filter((t) => t.average != null)
  chart(el('tat'), { title: 'Turnaround', horizontal: true, format: 'days', labels: tat.map((t) => t.label), showData: true,
    datasets: [{ label: 'Average', data: tat.map((t) => t.average), color: 1 }, { label: 'Target', data: tat.map((t) => t.target), tone: 'muted' }] })
}

export const alertList = (alerts) => html`<ul class="alert-list">${alerts.map((a) => html`<li class="alert-item"><span class="icon-tile tone-${a.severity}">${ico(a.severity === 'danger' ? 'triangle-alert' : 'circle-alert')}</span>
  <div class="min-w-0"><p class="bold">${a.title}</p><p class="muted text-xs">${a.text}</p></div></li>`)}</ul>`
