/** Compliance (7.1 - 7.4): statutory files and challans per locked payroll run, and the statutory settings. */
import { api, download } from '../../api.js'
import { $, formData, html, on, render } from '../../dom.js'
import { formatBytes, formatDate } from '../../format.js'
import { alertBox, badge, btn, emptyState, field, ico, openDrawer, openModal, setFieldErrors, skeletonRows, tabs, toast, withBusy } from '../../ui.js'
import { canCompliance, complianceHeading, inr, isoDate } from './common.js'

const FILES = { pf_ecr: 'PF ECR (EPFO)', esic: 'ESIC contribution', pt_register: 'PT register', salary_register: 'Salary register (Excel)', salary_register_pdf: 'Salary register (PDF)' }

export async function compliancePage(main) {
  render(main, html`${complianceHeading('Compliance', 'Statutory files, challans and registers for every locked payroll month.')}
    <div data-list>${skeletonRows(3, 'sk-block')}</div>`)
  const list = $('[data-list]', main)
  const load = async () => {
    let runs
    try { runs = await api.get('/compliance/files') } catch (err) { return render(list, alertBox('error', err.message)) }
    render(list, runs.length ? html`<div class="stack">${runs.map(({ run, files, challans, warnings }) => html`<section class="card">
        <div class="card-header"><div><h2 class="card-title">${ico('landmark')} ${run.label}</h2><p class="card-desc">${run.employees} employees · net ${inr(run.totals.net_pay || 0)}</p></div>
          <a class="btn btn-ghost btn-sm" href="#/attendance-payroll/payroll/${run.id}">Payroll run</a></div>
        <div class="card-body split"><div><p class="field-label mb-4">Files</p><ul class="list-divided">${files.map((f) => html`<li class="list-row"><span class="flex-1"><span class="bold">${FILES[f.kind]}</span>
            <span class="block muted text-xs">${f.name} · ${formatBytes(f.size_bytes)}</span></span>${btn(`Download ${f.name}`, { variant: 'outline', size: 'sm', icon: 'download', iconOnly: true, attrs: html`data-file="${f.id}" data-name="${f.name}"` })}</li>`)}</ul>
            ${warnings.length ? html`<details class="mt-2"><summary>${warnings.length} left out of the files</summary><ul class="reasons mt-2">${warnings.map((w) => html`<li>${w}</li>`)}</ul></details>` : ''}</div>
          <div><p class="field-label mb-4">Challans</p><ul class="list-divided">${challans.map((c) => html`<li class="list-row wrap"><span class="flex-1"><span class="bold">${c.kind.toUpperCase()} ${inr(c.amount)}</span>
            <span class="block muted text-xs">Due ${formatDate(c.due_date)}${c.paid_on ? ` · paid ${formatDate(c.paid_on)} · ${c.challan_number}` : ''}</span></span>
            ${c.paid_on ? badge('Paid', 'success', { dot: true }) : badge(c.overdue ? 'Overdue' : 'Due', c.overdue ? 'danger' : 'warning', { dot: true })}
            ${canCompliance('update') ? btn(`Record ${c.kind} payment`, { variant: 'ghost', size: 'sm', icon: 'pencil', iconOnly: true, attrs: `data-challan="${c.id}"` }) : ''}</li>`)}</ul></div></div></section>`)}</div>`
      : html`<div class="card">${emptyState({ icon: 'landmark', title: 'No statutory files yet', description: 'Files are created when a payroll run is locked.' })}</div>`)
  }
  on(list, 'click', '[data-file]', (e, b) => download(`/compliance/files/${b.dataset.file}/download`, b.dataset.name).catch((err) => toast.error('Download failed', err.message)))
  on(list, 'click', '[data-challan]', (e, b) => {
    const m = openModal({ title: 'Record challan payment', size: 'sm', body: html`<form class="stack" novalidate data-c>${field({ label: 'Challan / TRRN number', name: 'challan_number', required: true })}
      ${field({ label: 'Paid on', name: 'paid_on', type: 'date', value: isoDate(new Date()), required: true })}</form>`,
      footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Save', { icon: 'save', attrs: 'data-go' })}` })
    $('[data-go]', m.el).addEventListener('click', (ev) => withBusy(ev.currentTarget, async () => {
      const form = $('[data-c]', m.el)
      try { await api.put(`/compliance/challans/${b.dataset.challan}`, formData(form)); m.close(); toast.success('Challan recorded'); load() } catch (err) { setFieldErrors(form, { challan_number: err.message, ...err.fields }) }
    }))
  })
  load()
}

const KINDS = [{ id: 'pf', label: 'PF', icon: 'landmark' }, { id: 'esic', label: 'ESIC', icon: 'shield-check' }, { id: 'pt', label: 'Professional Tax', icon: 'scale' },
  { id: 'payroll', label: 'Payroll rules', icon: 'calculator' }, { id: 'claims', label: 'Claims & TA/DA', icon: 'receipt' }]

function summary(kind, c) {
  if (kind === 'pf') return [['Employee', `${c.employee_rate}%`], ['Employer', `${c.employer_rate}% (EPS ${c.eps_rate}%)`], ['EDLI / admin', `${c.edli_rate}% / ${c.admin_rate}%`],
    ['Wage ceiling', inr(c.wage_ceiling)], ['Employee PF on', c.restrict_to_ceiling ? 'wages up to the ceiling' : 'full PF wages'], ['PF wages', (c.wage_components || []).join(', ')]]
  if (kind === 'esic') return [['Employee', `${c.employee_rate}%`], ['Employer', `${c.employer_rate}%`], ['Applies up to gross', `${inr(c.wage_threshold)} / month`]]
  if (kind === 'pt') return [['Default state', c.default_state], ...Object.entries(c.states).map(([s, v]) => [s, v.slabs.map((x) => `> ${inr(x.above)}: ${inr(x.amount)}${x.february_amount ? ` (Feb ${inr(x.february_amount)})` : ''}`).join(' · ')])]
  if (kind === 'payroll') return [['Overtime rate', `${c.ot_multiplier}x of (${(c.ot_components || []).join(' + ')}) / ${c.ot_month_hours} h`], ['Overtime from', `${c.min_ot_minutes} min extra`]]
  return [['Reimbursement limits', Object.entries(c.reimbursement_limits).map(([k, v]) => `${k} ${inr(v)}`).join(' · ')], ['DA per day', Object.entries(c.travel.da_per_day).map(([k, v]) => `${k} ${inr(v)}`).join(' · ')]]
}

export async function statutoryPage(main) {
  render(main, html`${complianceHeading('Statutory settings', 'Rates, thresholds and slabs with effective dates. Payroll uses the version effective for the month.', '', '#/compliance-exit/statutory')}<div data-tabs>${skeletonRows(4)}</div>`)
  const host = $('[data-tabs]', main) // grab before awaiting: the user may navigate away meanwhile
  let rows
  try { rows = await api.get('/compliance/settings') } catch (err) { return render(host, alertBox('error', err.message)) }
  const draw = (kind, panel) => {
    const versions = rows.filter((r) => r.kind === kind)
    render(panel, html`<div class="stack">${canCompliance('update') ? html`<div>${btn('New version', { icon: 'plus', attrs: 'data-new' })}</div>` : ''}
      ${versions.map((v) => html`<section class="card"><div class="card-header"><div><h2 class="card-title">From ${formatDate(v.effective_from)}</h2>${v.note ? html`<p class="card-desc">${v.note}</p>` : ''}</div>
        ${v.current ? badge('In effect', 'success', { dot: true }) : new Date(v.effective_from) > new Date() ? badge('Upcoming', 'info', { dot: true }) : badge('Superseded', 'secondary')}</div>
        <div class="card-body"><dl class="dl">${summary(kind, v.config).map(([k, val]) => html`<div><dt>${k}</dt><dd>${val}</dd></div>`)}</dl></div></section>`)}</div>`)
    $('[data-new]', panel)?.addEventListener('click', () => editor(kind, versions[0]?.config || {}, async () => { rows = await api.get('/compliance/settings'); draw(kind, panel) }))
  }
  if (!host.isConnected) return
  tabs(host, { tabs: KINDS, onChange: (id, panel) => draw(id, panel) })
}

function editor(kind, config, done) {
  const next = new Date(new Date().getFullYear(), new Date().getMonth() + 1, 1)
  const d = openDrawer({ title: `New ${kind.toUpperCase()} version`, description: 'Starts from the latest version. Months already locked can\'t be changed.', body: html`<form id="stat-form" class="stack" novalidate>
    ${field({ label: 'Effective from', name: 'effective_from', type: 'date', value: isoDate(next), required: true })}
    ${field({ label: 'Rules (JSON)', name: 'config', type: 'textarea', value: JSON.stringify(config, null, 2), required: true, attrs: 'rows="18" spellcheck="false"', hint: 'Edit the numbers; keep the keys. Checked before saving.' })}
    ${field({ label: 'Note', name: 'note', placeholder: 'e.g. Gujarat PT notification dated 1 April 2027' })}<div data-error></div></form>`,
    footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Save version', { type: 'submit', icon: 'save', attrs: 'form="stat-form"' })}` })
  const form = $('#stat-form', d.body)
  form.elements.config.classList.add('json-editor')
  form.addEventListener('submit', (e) => {
    e.preventDefault()
    const v = formData(form)
    let parsed
    try { parsed = JSON.parse(v.config) } catch { return setFieldErrors(form, { config: 'This is not valid JSON' }) }
    withBusy($('button[type=submit]', d.el), async () => {
      try { await api.post('/compliance/settings', { kind, effective_from: v.effective_from, config: parsed, note: v.note || '' }); d.close(); toast.success('Statutory settings saved'); done() } catch (err) {
        render($('[data-error]', form), alertBox('error', 'Not saved', err.message))
      }
    })
  })
}
