/** Settings -> Analytics: minimum training data, risk thresholds, utilization alerts, turnaround targets and retraining. */
import { api } from '../../api.js'
import { $, formData, html, render } from '../../dom.js'
import { alertBox, btn, field, skeletonRows, toast, withBusy } from '../../ui.js'

const GROUPS = [
  ['attrition', 'Attrition risk', 'A change of the horizon or the minimums takes effect at the next training. Thresholds apply at once.', [
    ['min_rows', 'Minimum rows (employee-months)', '1'], ['min_exits', 'Minimum resignations', '1'], ['horizon_months', 'Predict resignations within (months)', '1'],
    ['medium_percent', 'Medium risk from (%)', '1'], ['high_percent', 'High risk from (%)', '1']]],
  ['forecast', 'Headcount forecast', '', [['min_months', 'Minimum complete months', '1']]],
  ['anomaly', 'Payroll anomalies', 'A higher share finds more, with more false alarms.', [['min_rows', 'Minimum payslips', '1'], ['min_months', 'Minimum payroll months', '1'], ['flag_percent', 'Share treated as unusual (%)', '0.5']]],
  ['utilization', 'Utilization alerts', '', [['low_percent', 'Low utilization below (%)', '1'], ['bench_days', 'Bench alert after (days)', '1'], ['drop_points', 'Alert when it drops by (points)', '1']]],
]

export async function analyticsSettings(panel) {
  render(panel, html`<div data-root>${skeletonRows(5)}</div>`)
  const root = $('[data-root]', panel)
  let d
  try { d = await api.get('/settings/analytics') } catch (err) { return render(root, alertBox('error', err.message)) }
  const s = d.settings
  const num = (section, name, label, step) => {
    const [min, max] = d.limits[`${section}.${name}`]
    return field({ label, name: `${section}.${name}`, type: 'number', value: s[section][name], required: true, attrs: `min="${min}" max="${max}" step="${step}"` })
  }
  render(root, html`<form class="stack" novalidate data-f>
    ${GROUPS.map(([section, title, desc, items]) => html`<section class="card"><div class="card-header"><div><h2 class="card-title">${title}</h2>${desc ? html`<p class="card-desc">${desc}</p>` : ''}</div></div>
      <div class="card-body grid-3">${items.map(([name, label, step]) => num(section, name, label, step))}</div></section>`)}
    <section class="card"><div class="card-header"><div><h2 class="card-title">Turnaround targets</h2><p class="card-desc">In calendar days.</p></div></div><div class="card-body grid-3">${Object.entries(d.processes).map(([k, label]) => num('targets', k, label, '0.5'))}</div></section>
    <section class="card"><div class="card-header"><h2 class="card-title">Retraining</h2></div><div class="card-body grid-3">${field({ label: 'Retrain when older than (days)', name: 'retrain_days', type: 'number', value: s.retrain_days, required: true, hint: 'Checked when the app starts and once a day.', attrs: 'min="1" max="365" step="1"' })}</div></section>
    <div data-error></div><div>${btn('Save analytics settings', { type: 'submit', icon: 'save' })}</div></form>`)
  const f = $('[data-f]', root)
  f.addEventListener('submit', (e) => {
    e.preventDefault()
    const body = { retrain_days: 0 }
    for (const [k, v] of Object.entries(formData(f))) {
      if (v === '' || Number.isNaN(Number(v))) return render($('[data-error]', f), alertBox('error', 'Not saved', 'Fill in every field with a number.'))
      const [section, name] = k.split('.')
      if (name) (body[section] ||= {})[name] = Number(v)
      else body[section] = Number(v)
    }
    withBusy($('[type=submit]', f), async () => {
      try { await api.put('/settings/analytics', body); render($('[data-error]', f), ''); toast.success('Analytics settings saved') } catch (err) { render($('[data-error]', f), alertBox('error', 'Not saved', err.message)) }
    })
  })
}
