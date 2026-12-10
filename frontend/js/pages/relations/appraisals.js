/** Appraisals (6.5, 6.6), KPIs per role (6.11) and increment planning (6.7). */
import { api } from '../../api.js'
import { auth } from '../../auth.js'
import { $, formData, html, on, render } from '../../dom.js'
import { formatCurrency, formatDate } from '../../format.js'
import { alertBox, badge, btn, chart, emptyState, field, openDrawer, openModal, pagedList, setFieldErrors, skeletonRows, tabs, toast, withBusy } from '../../ui.js'
import { R, heading, isHR, isStaff, status } from './common.js'

export async function appraisalsPage(main) {
  render(main, html`${heading('Appraisals', 'Self review, manager review and a weighted rating. Increments follow approval.', '', '#/employee-relations/appraisals')}<div data-tabs></div>`)
  const items = [auth.user.employee_id && { id: 'mine', label: 'My appraisal', icon: 'user' }, isStaff() && { id: 'team', label: 'Team reviews', icon: 'users' },
    isHR() && { id: 'cycles', label: 'Cycles', icon: 'calendar-range' }, isHR() && { id: 'kpis', label: 'KPIs by role', icon: 'target' },
    isStaff() && { id: 'increments', label: 'Increments', icon: 'trending-up' }].filter(Boolean)
  const renderers = { mine, team, cycles, kpis, increments }
  tabs($('[data-tabs]', main), { tabs: items, onChange: (id, panel) => renderers[id](panel) })
}

const scoreSelect = (name, value, lbl) => field({ label: lbl, name, type: 'select', value: value ?? '',
  options: [{ value: '', label: '—' }, ...[1, 2, 3, 4, 5].map((n) => ({ value: n, label: `${n} - ${['Poor', 'Below', 'Meets', 'Exceeds', 'Outstanding'][n - 1]}` }))] })

function resultCard(a) {
  if (a.status !== 'completed' || a.score == null) return ''
  const b = a.breakdown || {}
  return html`<section class="card card-pad mb-4"><p class="muted text-sm">Final rating</p><p class="text-lg bold">${a.rating} · ${a.score} / 5</p>
    <p class="muted text-xs">KPIs ${b.kpi_score ?? '—'} (${a.cycle.weights.kpi}%) · competencies ${b.competency_score ?? '—'} (${a.cycle.weights.competency}%)</p>
    ${a.manager_comments ? html`<p class="pre text-sm mt-2">${a.manager_comments}</p>` : ''}</section>`
}

async function mine(panel) {
  render(panel, skeletonRows(3))
  let rows
  try { rows = (await api.get(`${R}/appraisals`, { scope: 'mine' })).items } catch (err) { return render(panel, alertBox('error', err.message)) }
  if (!rows.length) return render(panel, html`<div class="card">${emptyState({ icon: 'target', title: 'No appraisals yet', description: 'You will be notified when a cycle starts.' })}</div>`)
  render(panel, html`<div class="stack" data-root>${rows.map((a) => html`<section class="card"><div class="card-header"><div><h2 class="card-title">${a.cycle.name}</h2>
      <p class="card-desc">Reviewer: ${a.reviewer?.full_name || 'HR'}</p></div>${status(a.status)}</div><div class="card-body">
      ${resultCard(a)}
      ${a.status === 'self_review' && a.cycle.status === 'active' ? html`<form class="stack" novalidate data-self="${a.id}">
          ${a.kpis.length ? a.kpis.map((k) => html`<div class="score-grid"><div><p class="bold">${k.name}</p><p class="muted text-xs">Target: ${k.target || '—'} · weight ${k.weight}</p></div>
            ${scoreSelect(`k${k.id}`, a.self_scores[k.id], `Your score for ${k.name}`)}</div>`) : html`<p class="muted text-sm">No KPIs are set for your role; add comments.</p>`}
          ${field({ label: 'Comments: achievements and challenges', name: 'comments', type: 'textarea', value: a.self_comments, attrs: 'rows="4"' })}
          <div class="toolbar">${btn('Save draft', { variant: 'outline', attrs: 'data-submit="0"' })}${btn('Submit self review', { icon: 'send', attrs: 'data-submit="1"' })}</div></form>`
        : html`<p class="muted text-sm">${a.status === 'manager_review' ? 'Self review submitted - waiting for your manager.' : ''}</p>
          ${a.kpis.length ? html`<ul class="list-divided">${a.kpis.map((k) => html`<li class="list-row justify-between"><span>${k.name}</span><span class="text-sm">You: ${a.self_scores[k.id] ?? '—'}${a.manager_scores ? ` · Manager: ${a.manager_scores[k.id] ?? '—'}` : ''}</span></li>`)}</ul>` : ''}`}
    </div></section>`)}</div>`)
  const root = $('[data-root]', panel)
  on(root, 'click', '[data-submit]', (e, b) => {
    e.preventDefault()
    const form = b.closest('form')
    const a = rows.find((x) => String(x.id) === form.dataset.self)
    const v = formData(form)
    const scores = Object.fromEntries(a.kpis.filter((k) => v[`k${k.id}`]).map((k) => [k.id, Number(v[`k${k.id}`])]))
    withBusy(b, async () => {
      try { await api.post(`${R}/appraisals/${a.id}/self`, { scores, comments: v.comments || '', submit: b.dataset.submit === '1' }); toast.success(b.dataset.submit === '1' ? 'Self review submitted' : 'Draft saved'); mine(panel) } catch (err) { toast.error('Not saved', err.message) }
    })
  })
}

async function team(panel) {
  const paged = pagedList(panel, { search: 'Name or code…',
    toolbar: html`<label class="sr-only" for="rev-st">Status</label><select class="select" id="rev-st" data-st>${[['', 'All reviews'], ['manager_review', 'Manager review'], ['self_review', 'Self review'], ['completed', 'Completed']].map(([v, l]) => html`<option value="${v}">${l}</option>`)}</select>`,
    fetch: ({ search, ...p }) => api.get(`${R}/appraisals`, { scope: isHR() ? 'all' : 'team', current: true, q: search, status: $('[data-st]', panel).value, ...p }),
    empty: { icon: 'users', title: 'No reviews waiting', description: 'Reviews appear here once your team submits their self reviews.' },
    draw: (rows) => html`<div class="card"><ul class="list-divided">${rows.map((a) => html`<li class="list-row wrap"><div class="flex-1 min-w-0"><p class="bold">${a.employee.full_name}</p>
      <p class="muted text-xs">${a.cycle.name}${a.reviewer ? ` · reviewer ${a.reviewer.full_name}` : ''}</p></div>${a.rating ? badge(`${a.rating} (${a.score})`, 'success') : ''}${status(a.status)}
      ${a.status === 'manager_review' ? btn(`Review ${a.employee.full_name}`, { size: 'sm', icon: 'pencil', attrs: `data-rev="${a.id}"` }) : ''}
      ${a.status === 'completed' && isHR() ? btn('Reopen', { size: 'sm', variant: 'ghost', attrs: `data-reopen="${a.id}"` }) : ''}</li>`)}</ul></div>` })
  const root = paged.root
  $('[data-st]', panel).addEventListener('change', () => paged.load({ resetPage: true }))
  on(root, 'click', '[data-reopen]', (e, b) => withBusy(b, async () => { try { await api.post(`${R}/appraisals/${b.dataset.reopen}/reopen`, {}); toast.success('Sent back to the reviewer'); paged.load() } catch (err) { toast.error('Not reopened', err.message) } }))
  on(root, 'click', '[data-rev]', (e, b) => {
    const a = paged.items().find((x) => String(x.id) === b.dataset.rev)
    const d = openDrawer({ title: `Review: ${a.employee.full_name}`, description: `${a.cycle.name} · KPIs ${a.cycle.weights.kpi}%, competencies ${a.cycle.weights.competency}%`, body: html`<form id="rev-form" class="stack" novalidate>
      ${a.self_comments ? alertBox('info', 'Employee comments', a.self_comments) : ''}
      ${a.kpis.map((k) => html`<div class="score-grid"><div><p class="bold">${k.name}</p><p class="muted text-xs">Target ${k.target || '—'} · weight ${k.weight} · self ${a.self_scores[k.id] ?? '—'}</p></div>
        ${scoreSelect(`k${k.id}`, a.manager_scores?.[k.id], `Score for ${k.name}`)}</div>`)}
      <p class="field-label">Competencies</p>${a.cycle.competencies.map((c) => html`<div class="score-grid"><p>${c}</p>${scoreSelect(`c_${c}`, a.competency_scores?.[c], `Score for ${c}`)}</div>`)}
      ${field({ label: 'Comments for the employee', name: 'comments', type: 'textarea', value: a.manager_comments || '', attrs: 'rows="4"' })}<div data-error></div></form>`,
      footer: html`${btn('Save draft', { variant: 'outline', attrs: 'data-s="0"' })}${btn('Submit review', { icon: 'send', attrs: 'data-s="1"' })}` })
    const form = $('#rev-form', d.body)
    d.el.querySelectorAll('[data-s]').forEach((sb) => sb.addEventListener('click', () => withBusy(sb, async () => {
      const v = formData(form)
      const scores = Object.fromEntries(a.kpis.filter((k) => v[`k${k.id}`]).map((k) => [k.id, Number(v[`k${k.id}`])]))
      const comp = Object.fromEntries(a.cycle.competencies.filter((c) => v[`c_${c}`]).map((c) => [c, Number(v[`c_${c}`])]))
      try {
        const out = await api.post(`${R}/appraisals/${a.id}/manager`, { scores, competency_scores: comp, comments: v.comments || '', submit: sb.dataset.s === '1' })
        d.close()
        toast.success(sb.dataset.s === '1' ? `Review submitted: ${out.rating}` : 'Draft saved', sb.dataset.s === '1' ? `Score ${out.score} / 5` : '')
        paged.load()
      } catch (err) { render($('[data-error]', form), alertBox('error', 'Not saved', err.message)) }
    })))
  })
}

async function cycles(panel) {
  render(panel, html`<div class="toolbar mb-4">${btn('New cycle', { icon: 'plus', attrs: 'data-new' })}</div><div data-root>${skeletonRows(3)}</div>`)
  const root = $('[data-root]', panel)
  let rows = []
  const load = async () => {
    rows = await api.get(`${R}/cycles`)
    render(root, rows.length ? html`<div class="stack">${rows.map((c) => html`<section class="card"><div class="card-header"><div><h2 class="card-title">${c.name}</h2>
        <p class="card-desc">${formatDate(c.period_start)} – ${formatDate(c.period_end)} · KPIs ${c.weights.kpi}% / competencies ${c.weights.competency}%${c.weights.self_share ? ` · self ${c.weights.self_share}% of KPI` : ''}</p></div>
        <span class="toolbar">${status(c.status)}${c.status === 'draft' ? html`${btn('Edit', { size: 'sm', variant: 'outline', attrs: `data-edit="${c.id}"` })}${btn('Launch', { size: 'sm', icon: 'send', attrs: `data-launch="${c.id}"` })}` : ''}
          ${c.status === 'active' ? btn('Close cycle', { size: 'sm', variant: 'outline', attrs: `data-close-c="${c.id}"` }) : ''}</span></div>
      <div class="card-body">${c.total ? html`<p class="text-sm mb-4">${c.total} appraisals · ${c.counts.self_review || 0} in self review · ${c.counts.manager_review || 0} with managers · ${c.counts.completed || 0} completed</p>
        <div data-dist="${c.id}"></div>` : html`<p class="muted text-sm">Bands: ${c.bands.map((b) => `${b.label} ≥ ${b.min} (+${b.increment}%)`).join(' · ')}</p>`}</div></section>`)}</div>`
      : html`<div class="card">${emptyState({ icon: 'calendar-range', title: 'No appraisal cycles', description: 'Create a cycle, set the weights and launch it.' })}</div>`)
    for (const c of rows) {
      const el = $(`[data-dist="${c.id}"]`, root)
      if (el && c.distribution.some((x) => x.count)) chart(el, { type: 'bar', horizontal: true, title: `${c.name} ratings`, labels: c.distribution.map((x) => x.label), datasets: [{ label: 'Employees', data: c.distribution.map((x) => x.count) }] })
    }
  }
  const form = (c) => {
    const bands = c?.bands || [{ min: 4.5, label: 'Outstanding', increment: 15 }, { min: 3.75, label: 'Exceeds expectations', increment: 10 }, { min: 3, label: 'Meets expectations', increment: 6 },
      { min: 2, label: 'Needs improvement', increment: 2 }, { min: 0, label: 'Unsatisfactory', increment: 0 }]
    const d = openDrawer({ title: c ? 'Edit cycle' : 'New appraisal cycle', body: html`<form id="cy-form" class="stack" novalidate>
      ${field({ label: 'Name', name: 'name', value: c?.name, required: true })}<div class="grid-2">${field({ label: 'Period from', name: 'period_start', type: 'date', value: c?.period_start, required: true })}
      ${field({ label: 'Period to', name: 'period_end', type: 'date', value: c?.period_end, required: true })}
      ${field({ label: 'KPI weight (%)', name: 'kpi', type: 'number', value: c?.weights.kpi ?? 70, attrs: 'min="0" max="100"' })}${field({ label: 'Competency weight (%)', name: 'competency', type: 'number', value: c?.weights.competency ?? 30, attrs: 'min="0" max="100"' })}
      ${field({ label: 'Self score share of each KPI (%)', name: 'self_share', type: 'number', value: c?.weights.self_share ?? 0, attrs: 'min="0" max="100"', hint: '0 = manager score only' })}</div>
      ${field({ label: 'Competencies (comma separated)', name: 'competencies', value: (c?.competencies || ['Communication', 'Teamwork', 'Ownership', 'Problem solving']).join(', ') })}
      ${field({ label: 'Rating bands (label: minimum score: increment %, one per line)', name: 'bands', type: 'textarea', attrs: 'rows="5"', value: bands.map((b) => `${b.label}: ${b.min}: ${b.increment}`).join('\n') })}
      <div data-error></div></form>`,
      footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Save cycle', { type: 'submit', icon: 'save', attrs: 'form="cy-form"' })}` })
    const f = $('#cy-form', d.body)
    f.addEventListener('submit', (e) => {
      e.preventDefault()
      const v = formData(f)
      let parsed
      try { parsed = v.bands.split('\n').filter((l) => l.trim()).map((l) => { const [label, min, inc] = l.split(':').map((x) => x.trim()); if (!label || isNaN(Number(min))) throw new Error(); return { label, min: Number(min), increment: Number(inc || 0) } }) } catch { return setFieldErrors(f, { bands: 'Use "Label: minimum: increment" on each line' }) }
      const body = { name: v.name, period_start: v.period_start, period_end: v.period_end, weights: { kpi: Number(v.kpi), competency: Number(v.competency), self_share: Number(v.self_share || 0) },
        bands: parsed, competencies: v.competencies.split(',').map((x) => x.trim()).filter(Boolean) }
      withBusy($('button[type=submit]', d.el), async () => {
        try { c ? await api.put(`${R}/cycles/${c.id}`, body) : await api.post(`${R}/cycles`, body); d.close(); toast.success('Cycle saved'); load() } catch (err) { render($('[data-error]', f), alertBox('error', 'Not saved', err.message)) }
      })
    })
  }
  $('[data-new]', panel).addEventListener('click', () => form(null))
  on(root, 'click', '[data-edit]', (e, b) => form(rows.find((c) => String(c.id) === b.dataset.edit)))
  on(root, 'click', '[data-launch]', (e, b) => withBusy(b, async () => { try { const c = await api.post(`${R}/cycles/${b.dataset.launch}/launch`, {}); toast.success('Cycle launched', `${c.total} employees asked for a self review.`); load() } catch (err) { toast.error('Not launched', err.message) } }))
  on(root, 'click', '[data-close-c]', (e, b) => withBusy(b, async () => { try { const c = await api.post(`${R}/cycles/${b.dataset.closeC}/close`, {}); toast.success('Cycle closed', c.incomplete ? `${c.incomplete} review(s) were not completed.` : ''); load() } catch (err) { toast.error('Not closed', err.message) } }))
  load().catch((err) => render(root, alertBox('error', err.message)))
}

async function kpis(panel) {
  const [list, lk] = await Promise.all([api.get(`${R}/kpis`), api.get('/lookups')])
  const byRole = {}
  for (const k of list) (byRole[k.designation.name] ||= []).push(k)
  render(panel, html`<div data-root><div class="toolbar mb-4">${btn('Add KPI', { icon: 'plus', attrs: 'data-new' })}</div>
    ${Object.keys(byRole).length ? html`<div class="grid-2">${Object.entries(byRole).map(([role, ks]) => html`<section class="card"><div class="card-header"><h2 class="card-title">${role}</h2></div>
      <div class="card-body"><ul class="list-divided">${ks.map((k) => html`<li class="list-row wrap"><span class="flex-1"><span class="bold">${k.name}</span><span class="block muted text-xs">Target: ${k.target || '—'}</span></span>
        ${badge(`Weight ${k.weight}`, 'outline')}${k.is_active ? '' : badge('Inactive', 'secondary')}
        ${btn(`Edit ${k.name}`, { variant: 'ghost', size: 'sm', icon: 'pencil', iconOnly: true, attrs: `data-edit="${k.id}"` })}</li>`)}</ul></div></section>`)}</div>`
      : html`<div class="card">${emptyState({ icon: 'target', title: 'No KPIs', description: 'Define KPIs for each role; they are copied into appraisals at launch.' })}</div>`}</div>`)
  const root = $('[data-root]', panel) // drawn again after each save: its click handler goes with it
  const form = (k = null) => {
    const m = openModal({ title: k ? `Edit ${k.name}` : 'Add KPI', size: 'sm', body: html`<form class="stack" novalidate data-f>
      ${field({ label: 'Role', name: 'designation_id', type: 'select', value: k?.designation.id, options: lk.designations.map((d) => ({ value: d.id, label: d.name })) })}
      ${field({ label: 'KPI', name: 'name', required: true, value: k?.name || '' })}${field({ label: 'Target', name: 'target', value: k?.target || '' })}
      ${field({ label: 'Weight', name: 'weight', type: 'number', value: k?.weight ?? 1, attrs: 'min="0.5" step="0.5"' })}
      ${k ? html`<label class="check-inline"><input type="checkbox" class="checkbox" name="is_active" ${k.is_active ? 'checked' : ''}> Active (inactive KPIs are left out of new appraisals)</label>` : ''}</form>`,
      footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn(k ? 'Save' : 'Add', { icon: k ? 'save' : 'plus', attrs: 'data-go' })}` })
    $('[data-go]', m.el).addEventListener('click', (e) => withBusy(e.currentTarget, async () => {
      const f = $('[data-f]', m.el)
      const v = formData(f)
      if (!v.name) return setFieldErrors(f, { name: 'Name the KPI' })
      const body = { designation_id: Number(v.designation_id), name: v.name, description: k?.description || '', target: v.target || '', weight: Number(v.weight || 1),
        is_active: k ? f.elements.is_active.checked : true }
      try {
        await (k ? api.put(`${R}/kpis/${k.id}`, body) : api.post(`${R}/kpis`, body))
        m.close(); toast.success(k ? 'KPI saved' : 'KPI added'); kpis(panel)
      } catch (err) { setFieldErrors(f, { name: err.message }) }
    }))
  }
  $('[data-new]', root).addEventListener('click', () => form())
  on(root, 'click', '[data-edit]', (e, b) => form(list.find((k) => String(k.id) === b.dataset.edit)))
}

async function increments(panel) {
  render(panel, skeletonRows(3))
  const [props, sugg] = await Promise.all([api.get(`${R}/increments`), api.get(`${R}/increments/suggestions`)])
  const open = sugg.filter((s) => !s.proposal_status || s.proposal_status === 'rejected' || s.proposal_status === 'cancelled')
  render(panel, html`<div data-root class="stack"><section class="card"><div class="card-header"><div><h2 class="card-title">Proposals</h2><p class="card-desc">Approved by the employee's manager, then Admin. Approval updates the salary structure.</p></div></div>
      <div class="card-body">${props.length ? html`<ul class="list-divided">${props.map((p) => html`<li class="list-row wrap"><div class="flex-1 min-w-0"><p class="bold">${p.employee.full_name} · +${p.percent}%</p>
        <p class="muted text-xs">Effective ${formatDate(p.effective_date)}${p.current_ctc != null ? ` · ${formatCurrency(p.current_ctc)} → ${formatCurrency(p.proposed_ctc)}` : ''}${p.reason ? ` · ${p.reason}` : ''}</p></div>
        ${status(p.status)}${p.approval_request_id && auth.can('approvals') ? html`<a class="btn btn-ghost btn-sm" href="#/approvals/${p.approval_request_id}">Approval</a>` : ''}</li>`)}</ul>` : html`<p class="muted text-sm">No proposals yet.</p>`}</div></section>
    <section class="card"><div class="card-header"><div><h2 class="card-title">Suggested from ratings</h2><p class="card-desc">Completed appraisals with the increment % of their rating band.</p></div></div>
      <div class="card-body">${open.length ? html`<ul class="list-divided">${open.slice(0, 40).map((s) => html`<li class="list-row wrap"><div class="flex-1 min-w-0"><p class="bold">${s.employee.full_name}</p>
        <p class="muted text-xs">${s.cycle} · ${s.rating} (${s.score})</p></div>${badge(`Suggested +${s.suggested_percent ?? 0}%`, 'info')}
        ${btn(`Propose increment for ${s.employee.full_name}`, { size: 'sm', variant: 'outline', icon: 'trending-up', attrs: `data-prop="${s.appraisal_id}"` })}</li>`)}</ul>` : html`<p class="muted text-sm">Nothing to propose.</p>`}</div></section></div>`)
  on($('[data-root]', panel), 'click', '[data-prop]', (e, b) => {
    const s = sugg.find((x) => String(x.appraisal_id) === b.dataset.prop)
    const next = new Date(new Date().getFullYear(), new Date().getMonth() + 1, 1)
    const m = openModal({ title: `Increment: ${s.employee.full_name}`, size: 'sm', description: `${s.rating} in ${s.cycle}`, body: html`<form class="stack" novalidate data-f>
      ${field({ label: 'Increment %', name: 'percent', type: 'number', value: s.suggested_percent ?? 0, attrs: 'step="0.5" min="-50" max="100"' })}
      ${field({ label: 'Effective from', name: 'effective_date', type: 'date', value: `${next.getFullYear()}-${String(next.getMonth() + 1).padStart(2, '0')}-01` })}
      ${field({ label: 'Reason', name: 'reason', value: `${s.cycle}: ${s.rating}` })}</form>`,
      footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Send for approval', { icon: 'send', attrs: 'data-go' })}` })
    $('[data-go]', m.el).addEventListener('click', (ev) => withBusy(ev.currentTarget, async () => {
      const v = formData($('[data-f]', m.el))
      try { await api.post(`${R}/increments`, { employee_id: s.employee.id, percent: Number(v.percent), effective_date: v.effective_date, reason: v.reason || '', appraisal_id: s.appraisal_id }); m.close(); toast.success('Increment sent for approval'); increments(panel) } catch (err) { setFieldErrors($('[data-f]', m.el), { percent: err.message }) }
    }))
  })
}
