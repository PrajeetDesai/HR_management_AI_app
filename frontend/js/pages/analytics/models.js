/** Model management: status, retraining and the version history (Admin and HR). */
import { api } from '../../api.js'
import { $, html, render } from '../../dom.js'
import { formatBytes, formatDate, formatDateTime } from '../../format.js'
import { alertBox, badge, btn, DataTable, descriptionList, emptyState, openDrawer, skeletonRows } from '../../ui.js'
import { A, accuracyText, bindRetrain, heading, needList } from './common.js'

const STATE = { ready: ['Ready', 'success'], not_trained: ['Not trained yet', 'warning'], not_enough_data: ['Not enough data', 'danger'] }
const LABELS = { attrition: 'Attrition risk', forecast: 'Headcount forecast', anomaly: 'Payroll anomalies' }

export function modelsPage(main) {
  render(main, html`<div data-page>${heading('Models', 'Trained models, their accuracy and when to retrain them.', btn('Retrain all', { icon: 'refresh-cw', attrs: 'data-retrain="all"' }), '#/analytics/models')}<div data-body>${skeletonRows(4, 'sk-block')}</div></div>`)
  const body = $('[data-body]', main)
  let data
  const load = async () => {
    try { data = await api.get(`${A}/models`) } catch (err) { return render(body, alertBox('error', err.message)) }
    render(body, html`<p class="glass-note muted text-sm mb-4">Models older than ${data.retrain_days} days are retrained automatically when the app starts. Change this in <a href="#/settings?tab=analytics">Settings → Analytics</a>.</p>
      <div class="grid-3 mb-6 stagger">${data.models.map((m) => html`<section class="card"><div class="card-header"><div><h2 class="card-title">${m.label}</h2><p class="card-desc">${m.method}</p></div>${badge(...STATE[m.state], { dot: true })}</div>
        <div class="card-body stack"><p class="muted text-sm">${m.description}</p>
          ${m.model ? descriptionList([['Version', m.model.version], ['Trained', html`${formatDate(m.model.trained_at)}${m.stale ? html` ${badge('old', 'warning')}` : ''}`], ['Rows used', m.model.rows_used.toLocaleString('en-IN')], ['Accuracy', accuracyText(m.model)]]) : ''}
          ${m.state === 'not_enough_data' ? alertBox('warning', 'Not enough data', m.message) : ''}${m.need.length && !m.enough_data ? needList(m.need) : ''}
          <div>${btn('Retrain', { variant: 'outline', size: 'sm', icon: 'refresh-cw', attrs: html`data-retrain="${m.kind}" aria-label="Retrain ${m.label}"` })}</div></div></section>`)}</div>
      <h2 class="section-head card-title mb-4">Version history</h2><div data-table></div>`)
    new DataTable($('[data-table]', body), { caption: 'Model versions', data: data.history.map((h) => ({ ...h, name: LABELS[h.kind] || h.kind })), pageSize: 10, searchable: false, onRowClick: details,
      empty: { icon: 'brain', title: 'No model has been trained', description: 'Use Retrain all once there is enough data.' },
      columns: [{ key: 'name', header: 'Model', sortable: true, render: (h) => html`<span class="bold">${h.name}</span> ${h.status === 'active' ? badge('In use', 'success') : badge('Earlier version', 'secondary')}` }, { key: 'version', header: 'Version', sortable: true },
        { key: 'trained_at', header: 'Training date', sortable: true, render: (h) => formatDateTime(h.trained_at) }, { key: 'rows_used', header: 'Rows used', sortable: true, render: (h) => h.rows_used.toLocaleString('en-IN') },
        { key: 'accuracy', header: 'Accuracy', sortable: true, render: (h) => html`<strong>${accuracyText(h)}</strong><p class="muted text-xs">${h.metric}</p>` },
        { key: 'trigger', header: 'Started by', render: (h) => h.trained_by || (h.trigger === 'auto' ? 'Automatic' : 'System') }] })
  }
  bindRetrain($('[data-page]', main), load)
  load()
}

/** Everything recorded about one version. */
function details(h) {
  const m = h.metrics || {}
  const bands = m.bands
  openDrawer({ title: `${LABELS[h.kind] || h.kind}, version ${h.version}`, body: html`<div class="stack">
    ${descriptionList([['Trained', formatDateTime(h.trained_at)], ['Started by', h.trained_by || (h.trigger === 'auto' ? 'Automatic' : 'System')], ['Data from', formatDate(h.data_from)], ['Data to', formatDate(h.data_to)], ['Rows used', h.rows_used.toLocaleString('en-IN')],
      ['Accuracy', accuracyText(h)], ['Measured as', h.metric], ['Time taken', h.seconds == null ? null : `${h.seconds} s`], ['File', h.has_file ? formatBytes(h.size_bytes) : 'removed (only the last 5 are kept)']])}
    ${h.kind === 'attrition' ? html`${descriptionList([['Resignations in the data', m.resignations], ['Resigned within the horizon', m.base_rate == null ? null : `${m.base_rate}% of rows`]])}
      ${bands ? html`<section><h3 class="mb-4">How the bands did in the test</h3><ul class="reasons">${['high', 'medium', 'low'].map((b) => html`<li>${b[0].toUpperCase() + b.slice(1)}: ${bands[b].rows} rows${bands[b].left == null ? '' : `, ${bands[b].left}% really resigned`}</li>`)}</ul></section>` : ''}
      ${m.importance?.length ? html`<section><h3 class="mb-4">Influence of each factor</h3><ul class="reasons">${m.importance.map((i) => html`<li>${i.label}: ${i.share}%</li>`)}</ul></section>` : ''}
      ${m.not_used?.length ? html`<p class="muted text-sm">Not used (too little data): ${m.not_used.join(', ')}</p>` : ''}` : ''}
    ${h.kind === 'forecast' ? descriptionList([['Method', m.method], ['Months of history', m.months], ['Series trained', m.series], ['Average error', m.mae == null ? null : `${m.mae} people`]]) : ''}
    ${h.kind === 'anomaly' ? descriptionList([['Wrong test payslips found', m.test_errors?.found == null ? null : `${(m.test_errors.found * 100).toFixed(0)}% of ${m.test_errors.tested}`], ['Normal payslips flagged', m.test_errors?.false_alarms == null ? null : `${(m.test_errors.false_alarms * 100).toFixed(1)}%`],
      ['Unusual payslips in the data', m.flagged_payslips]]) : ''}
    ${h.status === 'active' ? '' : emptyState({ icon: 'history', title: 'Earlier version', description: 'A newer version is in use.', compact: true })}</div>` })
}
