/** Shared helpers for the Analytics screens: navigation, filters that stay the same between screens, exports, model status. */
import { api, download } from '../../api.js'
import { auth } from '../../auth.js'
import { $, html, on, render } from '../../dom.js'
import { formatDateTime } from '../../format.js'
import { alertBox, btn, destroyCharts, emptyState, filterBar, ico, lastMonths, loading, pageHeader, progressBar, skeleton, subnav, toast, withBusy } from '../../ui.js'

export const A = '/analytics'
export const can = (action = 'view') => auth.can('analytics', action)
export const seesAttrition = () => auth.hasRole('admin', 'hr')
export const seesCosts = () => auth.can('employees', 'view_sensitive')

export const links = () => [
  { href: '#/analytics', label: 'Overview', icon: 'chart-column' },
  seesAttrition() && { href: '#/analytics/attrition', label: 'Attrition', icon: 'user-x' },
  { href: '#/analytics/forecast', label: 'Forecast', icon: 'chart-line' },
  { href: '#/analytics/utilization', label: 'Utilization', icon: 'gauge' },
  seesCosts() && { href: '#/analytics/costs', label: 'Costs', icon: 'indian-rupee' },
  { href: '#/analytics/turnaround', label: 'Turnaround', icon: 'hourglass' },
  can('update') && { href: '#/analytics/models', label: 'Models', icon: 'brain' },
].filter(Boolean)
export const heading = (title, desc, actions, active) => html`${pageHeader(title, desc, actions)}${subnav(links(), active, 'Analytics')}`

let metaCache = null
let metaUser = null
/** Departments, sites and permissions (loaded once per sign-in). */
export function meta() {
  if (metaUser !== auth.user?.id) { metaCache = null; filterState = null; metaUser = auth.user?.id }
  return (metaCache ||= api.get(`${A}/meta`).catch((err) => { metaCache = null; throw err }))
}

let filterState = null // kept while moving between the analytics screens
export const params = () => filterState || { ...lastMonths(12), department_id: '', site_id: '' }
export const queryString = (extra = {}) => new URLSearchParams(Object.entries({ ...params(), ...extra }).filter(([, v]) => v !== '' && v != null)).toString()

export const exportButtons = () => (can('export') ? html`${btn('Export Excel', { variant: 'outline', icon: 'file-spreadsheet', attrs: 'data-export="xlsx"' })}${btn('Export PDF', { variant: 'outline', icon: 'file-down', attrs: 'data-export="pdf"' })}` : '')

/**
 * Page frame: heading, filter row, body. `draw(body, data)` runs for every filter change; the old picture stays dimmed meanwhile.
 * fetch: () => promise of the data. section: what the export buttons export (exportExtra() adds parameters). dates: false hides the period filter.
 * bind(page): attach listeners for `actions`; called at once, so the buttons work while the figures are still loading.
 * Listeners go on `root`, which is replaced with the page - <main> stays, so listeners on it would pile up.
 */
export async function analyticsPage(main, { title, desc, path, section = 'all', dates = true, actions = '', exportExtra = () => ({}), fetch, draw, bind = () => {}, skeletons = 2 }) {
  render(main, html`<div data-page>${heading(title, desc, html`${actions}${exportButtons()}`, path)}<div data-filters></div>
    <div data-body>${loading(html`<div class="kpi-grid">${Array.from({ length: 4 }, () => skeleton('sk-block'))}</div><div class="chart-grid">${Array.from({ length: skeletons }, () => skeleton('sk-chart'))}</div>`)}</div></div>`)
  const root = $('[data-page]', main)
  const body = $('[data-body]', root)
  const page = { root, body, reload: async () => {} }
  on(root, 'click', '[data-export]', (e, b) => withBusy(b, async () => {
    const kind = b.dataset.export
    try { await download(`${A}/export.${kind}?${queryString({ section, ...exportExtra() })}`, `HR_analytics_${section}_${params().date_to}.${kind}`); toast.success('Export ready', 'The file was downloaded.') } catch (err) { toast.error('Export failed', err.message) }
  }))
  bind(page)
  let m
  try { m = await meta() } catch (err) { render(body, alertBox('error', "Couldn't load analytics", err.message)); return null }
  if (!body.isConnected) return null
  let seq = 0
  const load = async () => {
    const mine = ++seq
    body.classList.add('is-loading')
    try {
      const data = await fetch(params())
      if (mine !== seq || !body.isConnected) return
      destroyCharts()
      draw(body, data, m)
    } catch (err) {
      if (mine === seq) render(body, alertBox('error', "Couldn't load the figures", err.message))
    } finally {
      if (mine === seq) body.classList.remove('is-loading')
    }
  }
  filterBar($('[data-filters]', root), { value: params(), dates,
    selects: [{ name: 'department_id', label: 'Department', all: 'All departments', options: m.departments.map((d) => ({ value: d.id, label: d.name })) },
      { name: 'site_id', label: 'Site', all: 'All sites', options: m.sites.map((s) => ({ value: s.id, label: s.name })) }],
    onChange: (v) => { filterState = v; load() } })
  if (m.team_only) $('[data-filters]', root).insertAdjacentHTML('beforeend', String(html`<p class="status-line">${ico('info')} Figures cover you and your reporting line.</p>`))
  page.reload = load
  await load()
  return page
}

/** A titled chart card; fill it with chart($('[data-chart="id"]')). */
export const chartCard = (id, title, desc = '', { wide = false, link = '', extra = '' } = {}) => html`<section class="card ${wide ? 'wide' : ''}"><div class="card-header"><div><h2 class="card-title">${title}</h2>
  ${desc ? html`<p class="card-desc">${desc}</p>` : ''}</div>${link ? html`<a class="text-sm bold" href="${link}">Details</a>` : ''}</div><div class="card-body"><div data-chart="${id}"></div>${extra}</div></section>`
export const tableCard = (title, desc, table, actions = '') => html`<section class="card mb-6"><div class="card-header"><div><h2 class="card-title">${title}</h2>${desc ? html`<p class="card-desc">${desc}</p>` : ''}</div>${actions}</div>${table}</section>`

/** Progress towards the minimum training data. */
export const needList = (need) => html`<ul class="need-list">${need.map((n) => html`<li><p class="text-sm">${n.label[0].toUpperCase() + n.label.slice(1)}: <strong>${n.have}</strong> of ${n.need} needed</p>${progressBar((n.have / Math.max(1, n.need)) * 100, { label: n.label, showValue: false })}</li>`)}</ul>`

/** Shown instead of predictions when a model can't be used. Ready models return ''. */
export function modelNotice(status) {
  if (status.state === 'ready') return ''
  if (status.state === 'not_enough_data') return html`<section class="card mb-6" data-notice>${emptyState({ icon: 'brain', title: 'Not enough data', description: `${status.label} needs more history before it can be trained. The minimums are in Settings → Analytics.`, action: needList(status.need), compact: true })}</section>`
  return html`<section class="card mb-6" data-notice>${emptyState({ icon: 'brain', title: 'The model is not trained yet', description: 'It is trained automatically when the app starts (this can take a minute), or with the Retrain button.',
    action: can('update') ? btn('Retrain now', { icon: 'refresh-cw', attrs: `data-retrain="${status.kind}"` }) : '', compact: true })}</section>`
}

export const modelLine = (model, extra = '') => (model ? html`<p class="status-line">${ico('brain')}<span>Model version ${model.version}, trained ${formatDateTime(model.trained_at)}${model.rows_used ? ` on ${model.rows_used.toLocaleString('en-IN')} rows` : ''}</span>${extra}</p>` : '')

/** Accuracy in words for the model line and the models table. */
export const accuracyText = (m) => (m.accuracy == null ? 'not measured' : m.kind === 'attrition' ? `AUC ${m.accuracy.toFixed(2)}` : `${(m.accuracy * 100).toFixed(1)}%`)

export function bindRetrain(root, done) {
  on(root, 'click', '[data-retrain]', (e, b) => withBusy(b, async () => {
    try {
      const { results } = await api.post(`${A}/models/train`, { kind: b.dataset.retrain })
      for (const r of results) r.ok ? toast.success(`${r.label} trained`, r.message) : toast.warning(r.label, r.message)
      await done?.()
    } catch (err) { toast.error('Training failed', err.message) }
  }))
}
