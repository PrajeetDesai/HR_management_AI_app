/** Skill mapping (4.2) as a heatmap, and gap analysis (4.9) against skill requirements. */
import { api } from '../../api.js'
import { $, formData, html, on, render } from '../../dom.js'
import { alertBox, badge, btn, confirmDialog, emptyState, field, heatmap, openModal, pagedList, progressBar, setFieldErrors, skeletonRows, tabs, toast, withBusy } from '../../ui.js'
import { choosePerson } from '../people.js'
import { LEVELS, W, can, heading, lookups } from './common.js'

export async function skillsPage(main) {
  render(main, html`${heading('Skills & gaps', 'Who knows what, and where the team is short of skills.', '', '#/workforce-planning/skills')}<div data-tabs></div>`)
  tabs($('[data-tabs]', main), { tabs: [{ id: 'matrix', label: 'Skills matrix', icon: 'grid-3x3' }, { id: 'gaps', label: 'Gap analysis', icon: 'target' }],
    onChange: (id, panel) => (id === 'matrix' ? matrix(panel) : gaps(panel)) })
}

async function matrix(panel) {
  const lk = await lookups().catch(() => ({ departments: [] }))
  let catsLoaded = false
  const list = pagedList(panel, { pageSize: 50, search: 'Name or code…', skeletons: 5,
    toolbar: html`<label class="sr-only" for="sk-dept">Department</label><select class="select" id="sk-dept" data-dept><option value="">All departments</option>
      ${lk.departments.map((d) => html`<option value="${d.id}">${d.name}</option>`)}</select>
      <label class="sr-only" for="sk-cat">Category</label><select class="select" id="sk-cat" data-cat><option value="">All skill groups</option></select>
      ${can('create') ? btn('Assess a skill', { icon: 'plus', attrs: 'data-assess' }) : ''}`,
    fetch: async (p) => {
      const m = await api.get(`${W}/skills/matrix`, { ...p, department_id: $('[data-dept]', panel).value, category: $('[data-cat]', panel).value })
      if (!catsLoaded) {
        render($('[data-cat]', panel), html`<option value="">All skill groups</option>${m.categories.map((c) => html`<option value="${c}">${c}</option>`)}`)
        catsLoaded = true
      }
      return m.skills.length ? { ...m, items: m.employees } : { ...m, items: [], total: 0 }
    },
    draw: (people, m) => html`<section class="card card-pad">${heatmap({ label: 'Skills matrix', columns: m.skills.map((s) => s.name), legend: LEVELS,
      rows: people.map((e) => ({ label: e.full_name, sub: `${e.employee_code}${e.department ? ` · ${e.department}` : ''}`, values: m.skills.map((s) => e.levels[s.id]) })) })}</section>`,
    empty: { icon: 'grid-3x3', title: 'No skills recorded', description: 'Assess employees\' skills to build the matrix.' } })
  panel.querySelectorAll('[data-dept], [data-cat]').forEach((s) => s.addEventListener('change', () => list.load({ resetPage: true })))
  $('[data-assess]', panel)?.addEventListener('click', async () => {
    const [who, catalog] = await Promise.all([choosePerson(), api.get(`${W}/skills/catalog`)])
    const m = openModal({ title: 'Assess a skill', size: 'sm', description: 'Managers assess their team; HR anyone.', body: html`<form class="stack" novalidate data-f>
      ${field({ label: 'Employee', name: 'employee_id', type: 'select', options: who.options })}
      ${field({ label: 'Skill', name: 'skill_id', type: 'select', options: catalog.map((s) => ({ value: s.id, label: `${s.name} · ${s.category}` })) })}
      ${field({ label: 'Level', name: 'level', type: 'select', value: 3, options: LEVELS.map((l, i) => ({ value: i, label: i ? `${i} - ${l}` : 'Remove skill' })) })}</form>`,
      footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Save', { icon: 'save', attrs: 'data-go' })}` })
    who.bind($('[name=employee_id]', m.el))
    $('[data-go]', m.el).addEventListener('click', (e) => withBusy(e.currentTarget, async () => {
      const form = $('[data-f]', m.el)
      const v = formData(form)
      try { await api.put(`${W}/skills/${v.employee_id}`, { skill_id: Number(v.skill_id), level: Number(v.level) }); m.close(); toast.success('Skill saved'); list.load() } catch (err) { setFieldErrors(form, { employee_id: err.message }) }
    }))
  })
}

async function gaps(panel) {
  render(panel, html`${can('update') ? html`<div class="toolbar mb-4">${btn('Add requirement', { icon: 'plus', attrs: 'data-add' })}</div>` : ''}<div data-body>${skeletonRows(4)}</div>`)
  const body = $('[data-body]', panel)
  const load = async () => {
    let rows
    try { rows = await api.get(`${W}/gaps`) } catch (err) { return render(body, alertBox('error', err.message)) }
    render(body, rows.length ? html`<div class="stack">${rows.map((r) => html`<article class="card card-pad">
      <div class="offer-head"><div><p class="bold">${r.skill.name} · level ${r.min_level}+ (${LEVELS[r.min_level]})</p>
        <p class="muted text-xs">${r.department?.name || 'Company-wide'}${r.project ? ` · ${r.project.name}` : ''}${r.note ? ` · ${r.note}` : ''}</p></div>
        <span class="flex gap-2">${r.gap ? badge(`Short by ${r.gap}`, 'danger', { dot: true }) : badge('Requirement met', 'success', { dot: true })}
          ${can('update') ? btn(`Remove ${r.skill.name} requirement`, { variant: 'ghost', size: 'sm', icon: 'trash-2', iconOnly: true, attrs: `data-del="${r.id}"` }) : ''}</span></div>
      <div class="mt-2">${progressBar(Math.round(Math.min(1, r.available / r.needed) * 100), { label: `${r.skill.name}: ${r.available} of ${r.needed} available` })}
        <p class="muted text-xs">${r.available} of ${r.needed} people available</p></div>
      ${r.upskill_candidates.length ? html`<p class="text-xs mt-2">Could be trained: ${r.upskill_candidates.map((c) => `${c.full_name} (level ${c.level})`).join(', ')}</p>` : ''}</article>`)}</div>`
      : html`<div class="card">${emptyState({ icon: 'target', title: 'No skill requirements', description: 'Add the skills each department or project needs to see the gaps.' })}</div>`)
  }
  $('[data-add]', panel)?.addEventListener('click', async () => {
    const [lk, catalog] = await Promise.all([lookups(), api.get(`${W}/skills/catalog`)])
    const m = openModal({ title: 'Skill requirement', size: 'sm', body: html`<form class="stack" novalidate data-f>
      ${field({ label: 'Skill', name: 'skill_id', type: 'select', options: catalog.map((s) => ({ value: s.id, label: s.name })) })}
      ${field({ label: 'Department', name: 'department_id', type: 'select', options: [{ value: '', label: 'Company-wide' }, ...lk.departments.map((d) => ({ value: d.id, label: d.name }))] })}
      ${field({ label: 'Project', name: 'project_id', type: 'select', options: [{ value: '', label: 'Any' }, ...lk.projects.map((p) => ({ value: p.id, label: p.name }))] })}
      <div class="grid-2">${field({ label: 'Minimum level', name: 'min_level', type: 'select', value: 3, options: [1, 2, 3, 4, 5].map((i) => ({ value: i, label: `${i} - ${LEVELS[i]}` })) })}
        ${field({ label: 'People needed', name: 'needed', type: 'number', value: 2, attrs: 'min="1"' })}</div></form>`,
      footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Add', { icon: 'plus', attrs: 'data-go' })}` })
    $('[data-go]', m.el).addEventListener('click', (e) => withBusy(e.currentTarget, async () => {
      const v = formData($('[data-f]', m.el))
      try { await api.post(`${W}/requirements`, { skill_id: Number(v.skill_id), department_id: v.department_id ? Number(v.department_id) : null, project_id: v.project_id ? Number(v.project_id) : null, min_level: Number(v.min_level), needed: Number(v.needed || 1) }); m.close(); toast.success('Requirement added'); load() } catch (err) { toast.error('Not added', err.message) }
    }))
  })
  on(body, 'click', '[data-del]', async (e, b) => {
    if (!(await confirmDialog({ title: 'Remove this requirement?', description: 'It will no longer appear in the gap analysis.', confirmLabel: 'Remove', danger: true }))) return
    try { await api.delete(`${W}/requirements/${b.dataset.del}`); load() } catch (err) { toast.error('Not removed', err.message) }
  })
  load()
}
