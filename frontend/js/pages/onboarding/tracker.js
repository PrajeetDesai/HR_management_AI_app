/** Onboarding tracker: KPIs, where joiners are in the process, and the list of new joiners with progress. */
import { api } from '../../api.js'
import { $, debounce, formData, html, render } from '../../dom.js'
import { formatDate } from '../../format.js'
import {
  alertBox, animateCounters, avatar, badge, btn, DataTable, field, funnel, ico, kpiCard, openDrawer, progressBar, setFieldErrors, skeletonRows,
  toast, withBusy,
} from '../../ui.js'
import { O, can, heading, joinerStatusBadge, lookups, managerChoice, numOrNull, onboardingUsers } from './common.js'

const STEPS = [['documents', 'Documents'], ['verification', 'Verification'], ['employee_record', 'Employee record'], ['it', 'IT'],
  ['project', 'Project'], ['induction', 'Induction']]

export async function trackerPage(main, params, query = {}) {
  const actions = can('create') ? btn('Add joiner', { icon: 'user-plus', attrs: 'data-add' }) : ''
  render(main, html`${heading('Onboarding', 'Everyone joining the company, from documents to their first-week induction.', actions)}
    <div class="grid-4 stagger mb-6" data-kpis>${['In progress', 'Joining this week', 'Documents to review', 'Completed this month'].map((label) => kpiCard({ label, loading: true }))}</div>
    <div class="split mb-6"><div data-table class="min-w-0"></div>
      <section class="card"><div class="card-header"><div><h2 class="card-title">Where joiners are</h2><p class="card-desc">Current step of joiners in progress.</p></div></div>
        <div class="card-body" data-funnel>${skeletonRows(5, 'sk-line')}</div></section></div>`)
  $('[data-add]', main)?.addEventListener('click', () => joinerForm((j) => { location.hash = `#/onboarding/${j.id}` }))

  api.get(`${O}/summary`).then((s) => {
    render($('[data-kpis]', main), html`
      ${kpiCard({ label: 'In progress', value: s.in_progress, icon: 'user-check' })}
      ${kpiCard({ label: 'Joining this week', value: s.joining_this_week, icon: 'calendar-days', tone: 'info' })}
      ${kpiCard({ label: 'Documents to review', value: s.documents_to_review, icon: 'file-check', tone: 'warning' })}
      ${kpiCard({ label: 'Completed this month', value: s.completed_this_month, icon: 'badge-check', tone: 'success' })}`)
    animateCounters($('[data-kpis]', main))
    render($('[data-funnel]', main), funnel(STEPS.map(([id, label]) => ({ label, count: s.steps[id] || 0, href: `#/onboarding?step=${id}` })), { label: 'Joiners by current step' }))
  }).catch((err) => render($('[data-funnel]', main), alertBox('error', 'Summary unavailable', err.message)))

  const filters = { search: '', status: 'in_progress', step: query.step || '' }
  const toolbar = html`<div class="grow"><label class="sr-only" for="onb-search">Search joiners</label>
      <input class="input" type="search" id="onb-search" data-search placeholder="Search name or role…"></div>
    <label class="sr-only" for="onb-status">Status</label><select class="select" id="onb-status" data-status>
      ${[['in_progress', 'In progress'], ['completed', 'Completed'], ['cancelled', 'Cancelled'], ['', 'All']].map(([v, l]) => html`<option value="${v}">${l}</option>`)}</select>
    ${filters.step ? html`<span class="chip">${STEPS.find(([id]) => id === filters.step)?.[1] || filters.step}
      <button type="button" data-clear-step aria-label="Clear step filter">${ico('x')}</button></span>` : ''}`
  const table = new DataTable($('[data-table]', main), {
    caption: 'New joiners', pageSize: 20, toolbar,
    fetch: (p) => api.get(O, { ...p, ...filters, status: filters.status || null }),
    onRowClick: (j) => { location.hash = `#/onboarding/${j.id}` },
    empty: { icon: 'user-check', title: 'No joiners here', description: 'Candidates marked "Joined" in Recruitment appear here automatically.' },
    columns: [
      { key: 'full_name', header: 'Joiner', render: (j) => html`<div class="person">${avatar(j.full_name)}<div class="min-w-0">
        <a class="bold" href="#/onboarding/${j.id}">${j.full_name}</a><p class="muted text-xs truncate">${j.designation}${j.department ? ` · ${j.department.name}` : ''}</p>
        ${j.employee ? html`<p class="mono">${j.employee.employee_code}</p>` : ''}</div></div>` },
      { key: 'joining_date', header: 'Joining', render: (j) => formatDate(j.joining_date) },
      { key: 'percent', header: 'Progress', render: (j) => html`${progressBar(j.percent, { label: `${j.full_name}: onboarding progress` })}
        <p class="mt-2">${j.status === 'in_progress' ? html`<span class="muted text-xs">Next: ${j.current_step_label}</span>` : joinerStatusBadge(j.status)}</p>` },
      { key: 'flags', header: 'Attention', render: (j) => html`<span class="flex wrap gap-1">
        ${j.flagged_documents ? badge(`${j.flagged_documents} mismatch`, 'danger', { icon: 'triangle-alert' }) : ''}
        ${j.documents_to_review ? badge(`${j.documents_to_review} to review`, 'warning') : ''}
        ${j.missing_documents ? badge(`${j.missing_documents} missing`, 'outline') : ''}
        ${!j.flagged_documents && !j.documents_to_review && !j.missing_documents ? html`<span class="muted">—</span>` : ''}</span>` },
    ],
  })
  const statusSel = $('[data-status]', main)
  statusSel.value = filters.status
  $('[data-search]', main).addEventListener('input', debounce((e) => { filters.search = e.target.value.trim(); table.load({ resetPage: true }) }, 250))
  statusSel.addEventListener('change', (e) => { filters.status = e.target.value; table.load({ resetPage: true }) })
  $('[data-clear-step]', main)?.addEventListener('click', () => { location.hash = '#/onboarding' })
}

/** Add a joiner who didn't come through Recruitment (e.g. an internal transfer or a direct hire). */
export async function joinerForm(done) {
  const d = openDrawer({
    title: 'Add joiner', description: 'Candidates marked "Joined" in Recruitment are added automatically. Use this for direct hires.',
    body: skeletonRows(6),
    footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Add joiner', { type: 'submit', icon: 'user-plus', attrs: 'form="joiner-form"' })}`,
  })
  const [lk, manager, users] = await Promise.all([lookups().catch(() => ({ departments: [] })), managerChoice('Assign later'), onboardingUsers().catch(() => [])])
  render(d.body, html`<form id="joiner-form" class="stack" novalidate>
    ${field({ label: 'Full name (as on ID documents)', name: 'full_name', required: true, attrs: 'maxlength="150"' })}
    <div class="grid-2">
      ${field({ label: 'Personal email', name: 'email', type: 'email' })}${field({ label: 'Phone', name: 'phone', type: 'tel' })}
      ${field({ label: 'Designation', name: 'designation', required: true, attrs: 'maxlength="150"' })}
      ${field({ label: 'Department', name: 'department_id', type: 'select', options: [{ value: '', label: 'Choose' }, ...lk.departments.map((x) => ({ value: x.id, label: x.name }))] })}
      ${field({ label: 'Joining date', name: 'joining_date', type: 'date', required: true })}
      ${field({ label: 'Date of birth', name: 'date_of_birth', type: 'date' })}
      ${field({ label: 'Reporting manager', name: 'manager_id', type: 'select', options: manager.options })}
      ${field({ label: 'Technical lead', name: 'technical_lead_id', type: 'select', options: [{ value: '', label: 'Assign later' }, ...users.map((u) => ({ value: u.id, label: u.full_name }))] })}
    </div>
    <label class="check-inline"><input type="checkbox" class="checkbox" name="requires_experience_letter" checked> Experienced hire (an experience / relieving letter is required)</label>
    <div data-error></div></form>`)
  const form = $('#joiner-form', d.body)
  manager.bind($('[name=manager_id]', form))
  form.addEventListener('submit', (e) => {
    e.preventDefault()
    setFieldErrors(form, {})
    const v = formData(form)
    const errors = {}
    if (!v.full_name) errors.full_name = 'Enter the full name'
    if (!v.designation) errors.designation = 'Enter the designation'
    if (!v.joining_date) errors.joining_date = 'Pick the joining date'
    if (Object.keys(errors).length) return setFieldErrors(form, errors)
    withBusy($('button[type=submit]', d.el), async () => {
      try {
        const j = await api.post(O, { full_name: v.full_name, email: v.email || null, phone: v.phone || null, designation: v.designation,
          department_id: numOrNull(v.department_id), joining_date: v.joining_date, date_of_birth: v.date_of_birth || null,
          manager_id: numOrNull(v.manager_id), technical_lead_id: numOrNull(v.technical_lead_id),
          requires_experience_letter: form.elements.requires_experience_letter.checked })
        d.close()
        toast.success('Joiner added', 'Enter their ID details and upload documents next.')
        done?.(j)
      } catch (err) {
        setFieldErrors(form, err.fields)
        render($('[data-error]', form), alertBox('error', 'Could not add the joiner', err.message))
      }
    })
  })
}
