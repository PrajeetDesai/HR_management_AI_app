/** Settings -> Exit policy: notice period, gratuity, leave encashment and exit letter templates. */
import { api } from '../../api.js'
import { $, formData, html, on, render } from '../../dom.js'
import { alertBox, btn, checkboxGroup, checkedValues, field, setFieldErrors, skeletonRows, toast, withBusy } from '../../ui.js'
import { X, can } from './common.js'

const COMPONENTS = [['basic', 'Basic'], ['hra', 'HRA'], ['special_allowance', 'Special allowance'], ['other_allowances', 'Other allowances']]
const check = (name, label, on_) => html`<label class="check-inline"><input type="checkbox" class="checkbox" name="${name}" ${on_ ? 'checked' : ''}> ${label}</label>`
// The API's names of the fields in this form
const FIELDS = { notice_by_designation: 'by', 'gratuity.min_years': 'g_min', 'gratuity.days_per_year': 'g_days', 'gratuity.month_days': 'g_month', 'gratuity.round_up_after_months': 'g_round',
  'gratuity.cap': 'g_cap', 'gratuity.min_wage_percent': 'g_floor', 'gratuity.wage_components': 'g_comps', 'encashment.max_days': 'e_max', 'encashment.month_days': 'e_month',
  'encashment.leave_codes': 'e_codes', 'encashment.wage_components': 'e_comps' }
const num = (label, name, value, hint = '', step = '1') => field({ label, name, type: 'number', value, hint, attrs: `min="0" step="${step}"` })

export async function exitPolicy(panel) {
  render(panel, html`<div data-root>${skeletonRows(5)}</div>`)
  const root = $('[data-root]', panel)
  let data
  let letters = null
  try {
    data = await api.get('/settings/exit-policy')
    if (can('update')) letters = await api.get(`${X}/letter-templates`)
  } catch (err) { return render(root, alertBox('error', err.message)) }
  const p = data.policy
  const g = p.gratuity
  const e = p.encashment
  const comps = (name, chosen) => checkboxGroup({ name, legend: 'Wages are made up of', options: COMPONENTS.map(([value, label]) => ({ value, label, checked: chosen.includes(value) })) })
  render(root, html`<form class="stack" novalidate data-f>
    <section class="card"><div class="card-header"><div><h2 class="card-title">Notice period</h2><p class="card-desc">Calendar days, counted from the day after the resignation.</p></div></div><div class="card-body stack"><div class="grid-4">
      ${num('Notice (days)', 'notice_days', p.notice_days)}${num('Probation (months)', 'probation_months', p.probation_months)}${num('Notice in probation (days)', 'probation_notice_days', p.probation_notice_days)}
      ${num('Days in a month for recovery', 'notice_month_days', p.notice_month_days, 'Shortfall = monthly gross / this x days short')}</div>
      ${field({ label: 'Different notice by designation (code: days, one per line)', name: 'by', type: 'textarea', value: Object.entries(p.notice_by_designation).map(([k, v]) => `${k}: ${v}`).join('\n'), attrs: 'rows="3"',
        hint: `Codes: ${data.designations.map((d) => `${d.code} = ${d.name}`).join(', ')}` })}</div></section>
    <section class="card"><div class="card-header"><div><h2 class="card-title">Gratuity</h2><p class="card-desc">Wages x days per year / days in a month x years of service. Check these values against current law.</p></div></div><div class="card-body stack">
      ${check('g_enabled', 'Pay gratuity', g.enabled)}<div class="grid-4">${num('Minimum service (years)', 'g_min', g.min_years)}${num('Days per year of service', 'g_days', g.days_per_year, '', '0.5')}${num('Days in a month', 'g_month', g.month_days)}
      ${num('Round up after (months)', 'g_round', g.round_up_after_months, 'A longer part-year counts as a full year')}${num('Maximum (₹)', 'g_cap', g.cap, '0 = no maximum')}${num('Wages at least (% of gross)', 'g_floor', g.min_wage_percent, '0 = use only the components below')}</div>${comps('g_comps', g.wage_components)}</div></section>
    <section class="card"><div class="card-header"><h2 class="card-title">Leave encashment</h2></div><div class="card-body stack">${check('e_enabled', 'Pay unused leave', e.enabled)}${check('e_neg', 'Recover leave taken in excess', e.recover_negative)}
      <div class="grid-4">${num('Maximum days', 'e_max', e.max_days)}${num('Days in a month', 'e_month', e.month_days)}</div>
      ${checkboxGroup({ name: 'e_codes', legend: 'Leave types that are encashed', options: data.leave_types.map((t) => ({ value: t.code, label: t.name, checked: e.leave_codes.includes(t.code) })) })}${comps('e_comps', e.wage_components)}</div></section>
    <div data-error></div>${can('update') ? html`<div>${btn('Save exit policy', { type: 'submit', icon: 'save' })}</div>` : ''}</form>
    ${letters ? html`<section class="card mt-6"><div class="card-header"><div><h2 class="card-title">Letter templates</h2><p class="card-desc">Placeholders: ${Object.keys(letters.placeholders).map((k) => `{${k}}`).join(', ')}</p></div></div><div class="card-body stack">
      ${letters.templates.map((t) => html`<form class="stack-sm" novalidate data-tpl="${t.kind}">${field({ label: t.title, name: 'body', type: 'textarea', value: t.body, attrs: 'rows="10"' })}<div>${btn(`Save ${t.title.toLowerCase()}`, { type: 'submit', variant: 'outline', icon: 'save' })}</div></form>`)}</div></section>` : ''}`)
  const f = $('[data-f]', root)
  f.addEventListener('submit', (ev) => {
    ev.preventDefault()
    const v = formData(f)
    const n = (k) => Number(v[k])
    const by = {}
    for (const line of (v.by || '').split('\n').filter((l) => l.trim())) {
      const [code, days] = line.split(':').map((x) => x.trim())
      if (!code || !days || Number.isNaN(Number(days))) return setFieldErrors(f, { by: 'Use "CODE: days" on each line' })
      by[code] = Number(days)
    }
    const body = { notice_days: n('notice_days'), probation_months: n('probation_months'), probation_notice_days: n('probation_notice_days'), notice_month_days: n('notice_month_days'), notice_by_designation: by,
      gratuity: { enabled: f.elements.g_enabled.checked, min_years: n('g_min'), days_per_year: n('g_days'), month_days: n('g_month'), round_up_after_months: n('g_round'), cap: n('g_cap'), min_wage_percent: n('g_floor'), wage_components: checkedValues(f, 'g_comps') },
      encashment: { enabled: f.elements.e_enabled.checked, recover_negative: f.elements.e_neg.checked, max_days: n('e_max'), month_days: n('e_month'), leave_codes: checkedValues(f, 'e_codes'), wage_components: checkedValues(f, 'e_comps') } }
    withBusy($('button[type=submit]', f), async () => {
      try {
        await api.put('/settings/exit-policy', body)
        setFieldErrors(f)
        render($('[data-error]', f), '')
        toast.success('Exit policy saved', 'Draft settlements use it when recalculated.')
      } catch (err) {
        setFieldErrors(f, Object.fromEntries(Object.entries(err.fields || {}).map(([k, message]) => [FIELDS[k] || k, message])))
        render($('[data-error]', f), alertBox('error', 'Not saved', err.message))
      }
    })
  })
  on(root, 'submit', '[data-tpl]', (ev, form) => {
    ev.preventDefault()
    withBusy($('button[type=submit]', form), async () => {
      try { await api.put(`${X}/letter-templates/${form.dataset.tpl}`, { body: formData(form).body }); toast.success('Template saved') } catch (err) { setFieldErrors(form, { body: err.message }) }
    })
  })
}
