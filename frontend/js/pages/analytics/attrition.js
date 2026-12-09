/** Attrition monitoring (5.1) - HR and Admin only: risk per employee with reasons, trend and reasons for leaving. */
import { api } from '../../api.js'
import { $, html, on, render } from '../../dom.js'
import { formatDate } from '../../format.js'
import { alertBox, animateCounters, badge, btn, chart, DataTable, descriptionList, factorBars, ico, kpiCard, openDrawer, progressBar, riskBadge, skeletonRows } from '../../ui.js'
import { A, accuracyText, analyticsPage, bindRetrain, can, chartCard, modelLine, modelNotice, params } from './common.js'

export async function attritionPage(main) {
  await analyticsPage(main, { title: 'Attrition risk', desc: 'Who may resign in the coming months, and why. Visible only to HR and Admin.', path: '#/analytics/attrition', section: 'attrition',
    actions: can('update') ? btn('Retrain', { variant: 'outline', icon: 'refresh-cw', attrs: 'data-retrain="attrition"' }) : '', fetch: (p) => api.get(`${A}/attrition`, p), draw,
    bind: (page) => { bindRetrain(page.root, () => page.reload()); on(page.body, 'click', '[data-detail]', (e, b) => detail(b.dataset.detail)) } })
}

const changeText = (c) => (c == null ? html`<span class="muted text-xs">new</span>` : c === 0 ? html`<span class="muted text-xs">no change</span>`
  : html`<span class="trend ${c > 0 ? 'down' : 'up'}">${ico(c > 0 ? 'trending-up' : 'trending-down')}${c > 0 ? '+' : ''}${c} pts</span>`)

function draw(body, d) {
  const s = d.summary
  const ready = d.status.state === 'ready'
  const model = d.status.model
  const weak = ready && model.accuracy != null && model.accuracy < 0.6
  render(body, html`${modelNotice(d.status)}
    ${ready ? html`${modelLine(model, html`${badge(accuracyText(model), weak ? 'warning' : 'info')}${d.status.stale ? badge('Due for retraining', 'warning') : ''}<span>Scores of ${formatDate(s.scored_on)}</span>`)}
      ${alertBox(weak ? 'warning' : 'info', weak ? 'The model is weak on your data' : 'An estimate, not a decision', `The score is the estimated chance of resigning within ${d.horizon_months} months. Use it to start a supportive conversation, never as the reason for a decision about someone's pay, role or job.`)}` : ''}
    <div class="kpi-grid mt-4 stagger">
      ${kpiCard({ label: 'High risk', value: ready ? s.high : null, icon: 'triangle-alert', tone: 'danger', hint: `${d.thresholds.high}% or more` })}
      ${kpiCard({ label: 'Medium risk', value: ready ? s.medium : null, icon: 'circle-alert', tone: 'warning', hint: `${d.thresholds.medium}% to ${d.thresholds.high}%` })}
      ${kpiCard({ label: 'Low risk', value: ready ? s.low : null, icon: 'circle-check', tone: 'success', hint: `${s.scored} scored` })}
      ${kpiCard({ label: 'Expected resignations', value: ready ? s.expected : null, format: 'decimal', icon: 'door-open', tone: 'info', hint: `in ${d.horizon_months} months` })}
      ${kpiCard({ label: 'Serving notice', value: s.on_notice, icon: 'log-out', tone: 'warning', hint: 'not scored', href: '#/compliance-exit/exits' })}
      ${kpiCard({ label: 'Attrition', value: s.attrition_rate, format: 'percent1', icon: 'user-x', hint: `yearly, ${s.exits} exits` })}</div>
    ${ready ? html`<div class="mb-6" data-table></div>
      ${s.not_scored || s.too_new ? html`<p class="status-line">${ico('info')}<span>${[s.too_new ? `${s.too_new} in their first three months` : '', s.not_scored ? `${s.not_scored} who refused analytics consent` : ''].filter(Boolean).join(' and ')} are not scored.</span></p>` : ''}` : ''}
    <div class="chart-grid">${ready ? html`${chartCard('dept', 'Risk by department', 'Employees in each band')}
      <section class="card"><div class="card-header"><div><h2 class="card-title">What the model looks at</h2><p class="card-desc">Share of influence on the scores. Gender, age, religion and similar data are never used.</p></div></div>
        <div class="card-body"><ul class="stack-sm">${d.importance.map((i) => html`<li><p class="text-sm flex justify-between"><span>${i.label}</span><strong>${i.share}%</strong></p>${progressBar((i.share / Math.max(1, d.importance[0].share)) * 95, { label: i.label, showValue: false })}</li>`)}</ul></div></section>` : ''}
      ${chartCard('trend', 'Exits by month', 'Last working day in the month')}${chartCard('reasons', 'Reasons for leaving', 'Main reason in exit interviews')}</div>`)
  animateCounters(body)
  const el = (id) => $(`[data-chart="${id}"]`, body)
  chart(el('trend'), { title: 'Exits by month', stacked: true, labels: d.trend.labels, showData: true, datasets: [{ label: 'Resignations', data: d.trend.resignations, color: 1 }, { label: 'Other exits', data: d.trend.other, tone: 'muted' }] })
  chart(el('reasons'), { title: 'Reasons for leaving', horizontal: true, labels: d.exit_reasons.map((r) => r.label), showData: true, datasets: [{ label: 'Exit interviews', data: d.exit_reasons.map((r) => r.count), color: 1 }] })
  if (!ready) return
  chart(el('dept'), { title: 'Risk by department', stacked: true, horizontal: true, labels: d.by_department.map((r) => r.name), showData: true, datasets: [
    { label: 'High', data: d.by_department.map((r) => r.high), tone: 'danger' }, { label: 'Medium', data: d.by_department.map((r) => r.medium), tone: 'warning' }, { label: 'Low', data: d.by_department.map((r) => r.low), tone: 'muted' }] })
  let band = ''
  const filters = params()
  const table = new DataTable($('[data-table]', body), { caption: 'Attrition risk by employee', fetch: (p) => api.get(`${A}/attrition/employees`, { ...filters, ...p, band }), searchable: 'Name or code…', pageSize: 10,
    toolbar: html`<label class="sr-only" for="at-band">Risk band</label><select class="select" id="at-band" data-band><option value="">All bands</option><option value="high">High</option><option value="medium">Medium</option><option value="low">Low</option></select>`,
    onRowClick: (r) => detail(r.id), empty: { icon: 'user-check', title: 'Nobody in this band', description: 'Choose another band or filter.' },
    columns: [{ key: 'name', header: 'Employee', sortable: true, render: (r) => html`<span class="bold">${r.name}</span><p class="muted text-xs"><span class="mono">${r.code}</span> · ${r.designation} · ${r.department}</p>` },
      { key: 'score', header: 'Risk', sortable: true, render: (r) => html`${riskBadge(r.band)} <strong>${r.score}%</strong>` },
      { key: 'change', header: 'Change', sortable: true, render: (r) => changeText(r.change) },
      { key: 'reasons', header: 'Main reasons', render: (r) => (r.reasons.length ? html`<span class="reason-chips">${r.reasons.map((x) => html`<span class="chip">${x}</span>`)}</span>` : html`<span class="muted text-xs">No strong risk factor</span>`) },
      { key: 'open', header: 'Details', render: (r) => btn(`Why ${r.name} has this score`, { variant: 'ghost', size: 'sm', icon: 'eye', iconOnly: true, attrs: `data-detail="${r.id}"` }) }] })
  $('[data-band]', body).addEventListener('change', (e) => { band = e.target.value; table.load({ resetPage: true }) })
}

async function detail(id) {
  const d = openDrawer({ title: 'Attrition risk', description: 'Opening this is recorded in the audit log.', body: skeletonRows(6) })
  let r
  try { r = await api.get(`${A}/attrition/${id}`) } catch (err) { return render(d.body, alertBox('error', err.message)) }
  render(d.body, html`<div class="stack"><div class="flex justify-between items-center wrap gap-2"><div><h3>${r.name}</h3><p class="muted text-sm">${r.designation} · ${r.department} · ${r.site}</p></div>${riskBadge(r.band)}</div>
    <p class="text-lg">Chance of resigning within ${r.horizon_months} months: <strong>${r.score}%</strong></p>
    ${descriptionList([['Average for everyone', r.base_rate == null ? null : `${r.base_rate}%`], ['Previous score', r.previous == null ? null : `${r.previous}%`], ['Scored on', formatDate(r.scored_on)], ['Model version', r.model_version]])}
    <section><h3 class="mb-4">What moves this score</h3>${factorBars(r.factors.filter((f) => Math.abs(f.contribution) >= 0.02).slice(0, 12).map((f) => ({ text: f.text, value: f.contribution })), { up: 'Raises the risk', down: 'Lowers the risk', label: 'Factors behind the score' })}</section>
    ${alertBox('info', 'How to read this', 'The bars show how the model weighed each fact compared with the average employee. They are not proof of a cause.')}
    <a class="btn btn-outline" href="#/employees/${r.id}" data-close>${ico('user')}Open profile</a></div>`)
}
