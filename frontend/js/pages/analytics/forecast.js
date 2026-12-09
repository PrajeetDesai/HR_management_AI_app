/** Forecasting (4.3): headcount and hiring needs for the next 3-12 months. */
import { api } from '../../api.js'
import { $, html, render } from '../../dom.js'
import { animateCounters, badge, btn, chart, emptyState, kpiCard, simpleTable } from '../../ui.js'
import { A, accuracyText, analyticsPage, bindRetrain, can, chartCard, modelLine, needList, tableCard } from './common.js'
import { headcountForecastChart } from './overview.js'

let months = 6

export async function forecastPage(main) {
  await analyticsPage(main, { title: 'Forecast', desc: 'Headcount and hiring needs for the coming months (Holt-Winters).', path: '#/analytics/forecast', section: 'forecast', dates: false, exportExtra: () => ({ months }),
    actions: html`<label class="sr-only" for="fc-months">Months ahead</label><select class="select" id="fc-months" data-months>${[3, 6, 9, 12].map((n) => html`<option value="${n}" ${n === months ? 'selected' : ''}>Next ${n} months</option>`)}</select>
      ${can('update') ? btn('Retrain', { variant: 'outline', icon: 'refresh-cw', attrs: 'data-retrain="forecast"' }) : ''}`,
    fetch: ({ department_id, site_id }) => api.get(`${A}/forecast`, { department_id, site_id, months }), draw,
    bind: (page) => {
      bindRetrain(page.root, () => page.reload())
      $('[data-months]', page.root).addEventListener('change', (e) => { months = Number(e.target.value); page.reload() })
    } })
}

function draw(body, d, meta) {
  if (d.status !== 'ok') {
    return render(body, html`<div class="card">${d.status === 'not_enough_data'
      ? emptyState({ icon: 'chart-line', title: 'Not enough data', description: 'A forecast needs more complete months of headcount history. The minimum is in Settings → Analytics.', action: needList(d.need) })
      : emptyState({ icon: 'users', title: 'Too few employees', description: 'This selection has fewer than three employees. Choose a larger department or site.' })}</div>`)
  }
  const s = d.summary
  const whole = !meta.team_only
  render(body, html`${modelLine(d.model && { ...d.model, kind: 'forecast' }, html`${d.model ? badge(`${accuracyText({ ...d.model, kind: 'forecast' })} accurate in the test`, 'info') : ''}`)}
    ${d.model ? '' : html`<p class="status-line">Calculated now from the figures you can see.</p>`}
    <div class="kpi-grid stagger">
      ${kpiCard({ label: 'Headcount now', value: s.current, icon: 'users' })}
      ${kpiCard({ label: `Headcount ${s.end_label}`, value: s.end, format: 'decimal', icon: 'chart-line', tone: 'info', hint: `between ${s.end_low} and ${s.end_high}` })}
      ${kpiCard({ label: 'Expected exits', value: s.expected_exits, format: 'decimal', icon: 'door-open', tone: 'warning', hint: s.known_exits ? `${s.known_exits} already resigned` : 'nobody serving notice' })}
      ${kpiCard({ label: 'Hires to follow the trend', value: s.hires, icon: 'user-plus', tone: 'success', hint: `${s.replacement} replacements, ${s.growth} growth` })}
      ${s.hires_plan == null ? '' : kpiCard({ label: `Hires to reach the ${s.plan_year} plan`, value: s.hires_plan, icon: 'target', hint: 'from headcount plans', href: '#/workforce-planning' })}</div>
    <div class="chart-grid">${chartCard('head', 'Headcount', `${d.method}. The shaded band is the 80% interval.${d.mape == null ? '' : ` Average error on the last ${d.holdout_months} months: ${(d.mape * 100).toFixed(1)}%`}`, { wide: true })}
      ${chartCard('hires', 'Hires needed per month', 'Growth plus replacements')}${chartCard('exits', 'Exits', 'Past exits, then expected exits')}</div>
    ${tableCard('Month by month', '', simpleTable({ caption: 'Forecast by month', rows: d.forecast, columns: [{ header: 'Month', render: (r) => html`<span class="bold">${r.label}</span>` },
      { header: 'Headcount', key: 'headcount', amount: true }, { header: 'Range', amount: true, render: (r) => `${r.low} – ${r.high}` }, { header: 'Expected exits', amount: true, render: (r) => html`${r.exits}${r.known_exits ? html` <span class="muted text-xs">(${r.known_exits} resigned)</span>` : ''}` },
      { header: 'Hires needed', amount: true, render: (r) => html`<strong>${r.hires}</strong>` }] }))}
    ${d.departments.length ? tableCard('Hiring needs by department', `At the end of ${s.end_label}. Departments are forecast separately, so they don't add up exactly to the total.`, simpleTable({ caption: 'Hiring needs by department', rows: d.departments, columns: [
      { header: 'Department', render: (r) => html`<span class="bold">${r.name}</span>` }, { header: 'Now', key: 'current', amount: true }, { header: 'Plan', key: 'plan', amount: true }, { header: 'Forecast', key: 'forecast', amount: true },
      { header: 'Expected exits', render: (r) => html`${r.expected_exits}${r.known_exits ? html` <span class="muted text-xs">(${r.known_exits} resigned)</span>` : ''}`, amount: true },
      { header: 'Hires (trend)', key: 'hires_trend', amount: true }, ...(whole ? [{ header: 'Hires (plan)', key: 'hires_plan', amount: true }, { header: 'Open positions', key: 'open_positions', amount: true },
        { header: 'Still to open', amount: true, render: (r) => (r.to_open ? badge(r.to_open, 'warning') : badge('Covered', 'success')) }] : [])] })) : ''}`)
  animateCounters(body)
  const el = (id) => $(`[data-chart="${id}"]`, body)
  headcountForecastChart(el('head'), d)
  chart(el('hires'), { title: 'Hires needed', labels: d.forecast.map((r) => r.label), datasets: [{ label: 'Hires needed', data: d.forecast.map((r) => r.hires), color: 2 }], showData: true })
  const past = d.history.slice(-12)
  chart(el('exits'), { title: 'Exits', format: 'decimal', labels: [...past, ...d.forecast].map((r) => r.label), showData: true, datasets: [
    { label: 'Exits', data: [...past.map((r) => r.exits), ...d.forecast.map(() => null)], color: 4 }, { label: 'Expected', data: [...past.map(() => null), ...d.forecast.map((r) => r.exits)], tone: 'muted' }], stacked: true })
}
