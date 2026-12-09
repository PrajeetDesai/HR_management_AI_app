/** Cost analysis (5.3) and payroll cost analysis (5.5): per employee, department and project, month on month, with anomalies. */
import { api } from '../../api.js'
import { $, html, render } from '../../dom.js'
import { formatCurrency } from '../../format.js'
import { alertBox, animateCounters, badge, btn, chart, DataTable, emptyState, ico, kpiCard, simpleTable } from '../../ui.js'
import { A, analyticsPage, bindRetrain, can, chartCard, modelLine, modelNotice, params, tableCard } from './common.js'

export async function costsPage(main) {
  await analyticsPage(main, { title: 'Costs', desc: 'What people cost: payroll, employer contributions, reimbursements and exit payments.', path: '#/analytics/costs', section: 'costs',
    actions: can('update') ? btn('Retrain', { variant: 'outline', icon: 'refresh-cw', attrs: 'data-retrain="anomaly"' }) : '', fetch: (p) => api.get(`${A}/costs`, p), draw,
    bind: (page) => bindRetrain(page.root, () => page.reload()) })
}

const inr = (v) => formatCurrency(v)
export const changeCell = (c) => (c == null ? '—' : html`<span class="trend ${c > 0 ? 'down' : 'up'}">${c === 0 ? '' : ico(c > 0 ? 'trending-up' : 'trending-down')}${c > 0 ? '+' : ''}${c}%</span>`)

function draw(body, d) {
  if (!d.has_data) {
    return render(body, html`<div class="card">${emptyState({ icon: 'indian-rupee', title: 'No final payroll in this period', description: `Only reviewed and locked payroll counts.${d.draft_months.length ? ` Still draft: ${d.draft_months.join(', ')}.` : ''}` })}</div>`)
  }
  const latest = d.latest || {}
  const groupColumns = (first) => [{ header: first, render: (r) => html`<span class="bold">${r.name}</span>` }, { header: 'People', key: 'people', amount: true }, { header: 'Total', amount: true, render: (r) => inr(r.total) },
    { header: 'Share', amount: true, render: (r) => `${r.share}%` }, { header: 'Per employee and month', amount: true, render: (r) => inr(r.per_head) }, { header: 'Latest month', amount: true, render: (r) => inr(r.latest) },
    { header: 'Change', amount: true, render: (r) => changeCell(r.change) }]
  const found = d.anomalies
  const anomalyReady = d.anomaly_status.state === 'ready'
  render(body, html`${d.draft_months.length ? html`<div class="mb-4">${alertBox('info', `Draft payroll is left out: ${d.draft_months.join(', ')}`, 'It is included once the run is reviewed or locked.')}</div>` : ''}
    <div class="kpi-grid stagger">
      ${kpiCard({ label: 'Total cost', value: d.total, format: 'inr', icon: 'wallet', hint: 'in this period' })}
      ${kpiCard({ label: 'Average month', value: d.average, format: 'inr', icon: 'calendar-days', tone: 'info' })}
      ${kpiCard({ label: latest.label || 'Latest month', value: latest.total, format: 'inr', icon: 'indian-rupee', delta: latest.change, invert: true, hint: `${latest.people || 0} people paid` })}
      ${kpiCard({ label: 'Per employee and month', value: d.per_head, format: 'inr', icon: 'user', tone: 'success' })}
      ${kpiCard({ label: 'Unusual payslips', value: anomalyReady ? found.payslips.length : null, icon: 'scan-text', tone: found.payslips.length ? 'warning' : 'success' })}
      ${kpiCard({ label: 'Unusual departments', value: anomalyReady ? found.departments.length : null, icon: 'building-2', tone: found.departments.length ? 'warning' : 'success' })}</div>
    <div class="chart-grid">${chartCard('trend', 'Cost by month', 'Employer cost of reviewed and locked payroll', { wide: true })}${chartCard('head', 'Cost per employee', 'Monthly average of people paid')}${chartCard('dept', 'By department', 'Share of the total')}</div>
    ${tableCard('Month on month', '', simpleTable({ caption: 'Cost by month', rows: d.trend.filter((t) => t.people), columns: [{ header: 'Month', render: (t) => html`<span class="bold">${t.label}</span>` },
      ...Object.entries(d.parts).map(([k, l]) => ({ header: l, amount: true, render: (t) => inr(t[k]) })), { header: 'Total', amount: true, render: (t) => html`<strong>${inr(t.total)}</strong>` }, { header: 'People', key: 'people', amount: true },
      { header: 'Change', amount: true, render: (t) => changeCell(t.change) }] }))}
    ${modelNotice(d.anomaly_status)}
    ${anomalyReady ? tableCard('Unusual payroll cost', 'Found by an Isolation Forest. Check them: a raise, bonus or arrears can be correct.', html`<div class="card-body">${modelLine(d.anomaly_status.model)}<h3>Departments</h3></div>
      ${simpleTable({ caption: 'Unusual department costs', rows: found.departments, empty: 'No unusual department cost in this period.', columns: [{ header: 'Month', key: 'label' }, { header: 'Department', render: (a) => html`<span class="bold">${a.department}</span>` },
        { header: 'Cost', amount: true, render: (a) => inr(a.cost) }, { header: 'Usual', amount: true, render: (a) => inr(a.expected) }, { header: 'Why', render: reasons }] })}
      <div class="card-body"><h3 class="mb-4">Payslips</h3><div data-slips></div></div>`) : ''}
    ${tableCard('Departments', '', simpleTable({ caption: 'Cost by department', rows: d.departments, columns: groupColumns('Department') }))}
    ${tableCard('Projects', 'Payroll follows the project people were on in each month.', simpleTable({ caption: 'Cost by project', rows: d.projects, columns: groupColumns('Project') }))}
    <section class="mb-6"><h2 class="section-head card-title mb-4">Cost per employee</h2><div data-people></div></section>`)
  animateCounters(body)
  const el = (id) => $(`[data-chart="${id}"]`, body)
  const paid = d.trend.filter((t) => t.people)
  const labels = paid.map((t) => t.label)
  chart(el('trend'), { title: 'Cost by month', stacked: true, format: 'inr', labels, showData: true, datasets: Object.entries(d.parts).map(([k, l], i) => ({ label: l, data: paid.map((t) => t[k]), color: i + 1 })) })
  chart(el('head'), { type: 'line', title: 'Cost per employee', format: 'inr', labels, showData: true, datasets: [{ label: 'Per employee', data: paid.map((t) => t.per_head), color: 5 }] })
  chart(el('dept'), { title: 'Cost by department', horizontal: true, format: 'inr', labels: d.departments.map((r) => r.name), showData: true, datasets: [{ label: 'Total cost', data: d.departments.map((r) => r.total), color: 1 }] })
  if (anomalyReady) {
    new DataTable($('[data-slips]', body), { caption: 'Unusual payslips', data: found.payslips, pageSize: 10, searchable: true, empty: { icon: 'circle-check', title: 'No unusual payslips', description: 'Nothing stands out in this period.' },
      columns: [{ key: 'label', header: 'Month' }, { key: 'name', header: 'Employee', sortable: true, render: (a) => html`<a class="bold" href="#/employees/${a.employee_id}">${a.name}</a><p class="muted text-xs"><span class="mono">${a.code}</span> · ${a.department}</p>` },
        { key: 'gross', header: 'Gross pay', sortable: true, render: (a) => html`<span class="amount">${inr(a.gross)}</span>` }, { key: 'expected', header: 'Usual', sortable: true, render: (a) => html`<span class="amount">${inr(a.expected)}</span>` },
        { key: 'why', header: 'Why', render: reasons }] })
  }
  const filters = params()
  new DataTable($('[data-people]', body), { caption: 'Cost per employee', fetch: (p) => api.get(`${A}/costs/employees`, { ...filters, ...p }), searchable: 'Name or code…', pageSize: 10, sort: { key: 'total', order: 'desc' },
    columns: [{ key: 'name', header: 'Employee', sortable: true, render: (e) => html`<a class="bold" href="#/employees/${e.id}">${e.name}</a><p class="muted text-xs"><span class="mono">${e.code}</span> · ${e.department}</p>` },
      { key: 'project', header: 'Project', sortable: true }, { key: 'months', header: 'Months', sortable: true }, { key: 'total', header: 'Total', sortable: true, render: (e) => html`<span class="amount">${inr(e.total)}</span>` },
      { key: 'average', header: 'Average month', sortable: true, render: (e) => html`<span class="amount">${inr(e.average)}</span>` },
      { key: 'latest', header: 'Latest month', sortable: true, render: (e) => html`<span class="amount">${inr(e.latest)}</span> <span class="muted text-xs">${e.latest_month}</span>` }, { key: 'change', header: 'Change', sortable: true, render: (e) => changeCell(e.change) }] })
}

const reasons = (a) => html`<span class="reason-chips">${a.reasons.map((r) => badge(r, 'warning'))}</span>`
