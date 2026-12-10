/** Jobs list: recruitment KPIs, hiring funnel, requisitions table, requisition form (with JD drafting) and offer template. */
import { api } from '../../api.js'
import { $, debounce, formData, html, render } from '../../dom.js'
import {
  alertBox, animateCounters, btn, confirmDialog, DataTable, field, funnel, kpiCard, openDrawer, setFieldErrors, skeletonRows, tagInput, toast, withBusy,
} from '../../ui.js'
import {
  R, can, clearLookups, departments, experienceRange, heading, jobStatusBadge, numOrNull, recruiters, skillNames,
} from './common.js'

const STATUS_OPTIONS = [['', 'All statuses'], ['draft', 'Draft'], ['pending_approval', 'Pending approval'], ['open', 'Open'],
  ['on_hold', 'On hold'], ['closed', 'Closed'], ['rejected', 'Rejected']]

export async function jobsPage(main) {
  const actions = html`${can('update') ? btn('Offer template', { variant: 'outline', icon: 'file-pen-line', attrs: 'data-template' }) : ''}
    ${can('create') ? btn('New requisition', { icon: 'plus', attrs: 'data-add' }) : ''}`
  render(main, html`${heading('Jobs', 'Requisitions, approvals and hiring progress for every role.', actions)}
    <div class="kpi-row stagger mb-6" data-kpis>${['Open jobs', 'Pending approval', 'Active candidates', 'Interviews (7 days)', 'Offers in progress'].map((label) => kpiCard({ label, loading: true }))}</div>
    <div class="split mb-6">
      <div data-table class="min-w-0"></div>
      <section class="card"><div class="card-header"><div><h2 class="card-title">Hiring funnel</h2><p class="card-desc">Candidates in open and on-hold jobs.</p></div></div>
        <div class="card-body" data-funnel>${skeletonRows(5, 'sk-line')}</div></section>
    </div>`)

  api.get(`${R}/summary`).then((s) => {
    const k = s.kpis
    render($('[data-kpis]', main), html`
      ${kpiCard({ label: 'Open jobs', value: k.open_jobs, icon: 'briefcase-business' })}
      ${kpiCard({ label: 'Pending approval', value: k.pending_requisitions, icon: 'clipboard-check', tone: 'warning', href: '#/approvals' })}
      ${kpiCard({ label: 'Active candidates', value: k.active_candidates, icon: 'users', tone: 'info', href: '#/recruitment/pipeline' })}
      ${kpiCard({ label: 'Interviews (7 days)', value: k.interviews_next_7_days, icon: 'calendar-clock', tone: 'success' })}
      ${kpiCard({ label: 'Offers in progress', value: k.offers_pending, icon: 'handshake', tone: 'primary' })}`)
    animateCounters($('[data-kpis]', main))
    render($('[data-funnel]', main), funnel(s.funnel.map((f) => ({ label: f.label, count: f.count })), { label: 'Hiring funnel' }))
  }).catch((err) => render($('[data-funnel]', main), alertBox('error', 'Summary unavailable', err.message)))

  const filters = { search: '', status: '' }
  const toolbar = html`<div class="grow"><label class="sr-only" for="job-search">Search jobs</label>
      <input class="input" type="search" id="job-search" data-search placeholder="Search title, code or location…"></div>
    <label class="sr-only" for="job-status">Status</label><select class="select" id="job-status" data-status>${STATUS_OPTIONS.map(([v, l]) => html`<option value="${v}">${l}</option>`)}</select>`
  const table = new DataTable($('[data-table]', main), {
    caption: 'Job requisitions', pageSize: 10, toolbar,
    fetch: (p) => api.get(`${R}/jobs`, { ...p, ...filters }),
    onRowClick: (j) => { location.hash = `#/recruitment/jobs/${j.id}` },
    empty: { icon: 'briefcase-business', title: 'No jobs found', description: can('create') ? 'Create a requisition to start hiring.' : 'Try another filter.' },
    columns: [
      { key: 'title', header: 'Role', render: (j) => html`<a class="bold" href="#/recruitment/jobs/${j.id}">${j.title}</a>
        <p class="muted text-xs"><span class="mono">${j.code}</span> · ${j.department?.name || 'No department'} · ${j.location || 'Any location'}${j.remote_ok ? ' (remote)' : ''}</p>` },
      { key: 'status', header: 'Status', render: (j) => jobStatusBadge(j.status) },
      { key: 'stage_counts', header: 'Candidates', render: (j) => {
        const c = j.stage_counts || {}
        const total = Object.values(c).reduce((a, b) => a + b, 0)
        return html`<span class="bold">${total}</span><p class="muted text-xs">${c.interview || 0} interviewing · ${c.offer || 0} offer</p>`
      } },
      { key: 'openings', header: 'Openings', render: (j) => html`${j.openings}<p class="muted text-xs">${experienceRange(j.experience_min, j.experience_max)}</p>` },
    ],
  })
  $('[data-search]', main).addEventListener('input', debounce((e) => { filters.search = e.target.value.trim(); table.load({ resetPage: true }) }, 250))
  $('[data-status]', main).addEventListener('change', (e) => { filters.status = e.target.value; table.load({ resetPage: true }) })
  $('[data-add]', main)?.addEventListener('click', () => jobForm(null, (saved) => { location.hash = `#/recruitment/jobs/${saved.id}` }))
  $('[data-template]', main)?.addEventListener('click', offerTemplateEditor)
}

/** Create or edit a requisition. HR enters role, skills, experience and location; the JD can be drafted by AI (or a template) and edited. */
export async function jobForm(job, done) {
  const d = openDrawer({
    title: job ? 'Edit requisition' : 'New requisition',
    description: 'Role details, hiring criteria and the job description. It is saved as a draft until you submit it for approval.',
    body: skeletonRows(6),
    footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn(job ? 'Save changes' : 'Create requisition', { type: 'submit', icon: 'save', attrs: 'form="job-form"' })}`,
  })
  let depts = []
  let users = []
  let skills = []
  try { [depts, users, skills] = await Promise.all([departments(), recruiters(), skillNames()]) } catch { /* the form still works without suggestions */ }
  const opt = (list, label) => [{ value: '', label }, ...list]
  render(d.body, html`<form id="job-form" class="stack" novalidate>
    ${field({ label: 'Role title', name: 'title', value: job?.title, required: true, attrs: 'maxlength="150"' })}
    <div class="grid-2">
      ${field({ label: 'Department', name: 'department_id', type: 'select', value: job?.department?.id ?? '', options: opt(depts.map((x) => ({ value: x.id, label: x.name })), 'No department') })}
      ${field({ label: 'Hiring manager', name: 'hiring_manager_id', type: 'select', value: job?.hiring_manager?.id ?? '', options: opt(users.map((u) => ({ value: u.id, label: u.full_name })), 'Not assigned'),
        hint: 'Approves offers for this job.' })}
      ${field({ label: 'Location', name: 'location', value: job?.location, placeholder: 'e.g. Pune', attrs: 'maxlength="120"' })}
      ${field({ label: 'Employment type', name: 'employment_type', type: 'select', value: job?.employment_type || 'full_time',
        options: [['full_time', 'Full-time'], ['part_time', 'Part-time'], ['contract', 'Contract'], ['internship', 'Internship']].map(([value, label]) => ({ value, label })) })}
      ${field({ label: 'Openings', name: 'openings', type: 'number', value: job?.openings || 1, required: true, attrs: 'min="1" max="500"' })}
      <label class="check-inline mt-6"><input type="checkbox" class="checkbox" name="remote_ok" ${job?.remote_ok ? 'checked' : ''}> Remote friendly</label>
      ${field({ label: 'Minimum experience (years)', name: 'experience_min', type: 'number', value: job?.experience_min ?? 0, attrs: 'min="0" max="50" step="0.5"' })}
      ${field({ label: 'Maximum experience (years)', name: 'experience_max', type: 'number', value: job?.experience_max ?? '', attrs: 'min="0" max="50" step="0.5"' })}
      ${field({ label: 'Budget from (₹ per year)', name: 'salary_min', type: 'number', value: job?.salary_min ?? '', attrs: 'min="0" step="10000"' })}
      ${field({ label: 'Budget to (₹ per year)', name: 'salary_max', type: 'number', value: job?.salary_max ?? '', attrs: 'min="0" step="10000"' })}
    </div>
    <div data-skills-required></div>
    <div data-skills-preferred></div>
    <section class="card card-pad stack-sm">
      <div class="flex items-center justify-between wrap gap-2"><div><h3 class="card-title">Job description</h3>
        <p class="card-desc">Draft it from the details above, then edit freely.</p></div>
        ${btn('Draft job description', { variant: 'outline', icon: 'sparkles', attrs: 'data-jd' })}</div>
      ${field({ label: 'Anything else the draft should mention?', name: 'notes', type: 'textarea', placeholder: 'e.g. travel to sites twice a month; SAP experience is a plus', attrs: 'rows="2" maxlength="1000"' })}
      <p class="muted text-xs" data-jd-source aria-live="polite"></p>
      ${field({ label: 'Job description', name: 'description', type: 'textarea', value: job?.description, attrs: 'rows="14"' })}
    </section>
    <div data-error></div></form>`)
  const form = $('#job-form', d.body)
  const must = tagInput($('[data-skills-required]', form), { label: 'Must-have skills', name: 'skills_required', value: job?.skills_required || [], suggestions: skills,
    hint: 'Used for screening: candidates missing these are marked down.' })
  const nice = tagInput($('[data-skills-preferred]', form), { label: 'Preferred skills', name: 'skills_preferred', value: job?.skills_preferred || [], suggestions: skills,
    hint: 'Nice to have. Press Enter or comma to add.' })

  $('[data-jd]', form).addEventListener('click', (e) => withBusy(e.currentTarget, async () => {
    const v = formData(form)
    if (!v.title) return setFieldErrors(form, { title: 'Enter the role title first' })
    if (form.elements.description.value.trim() && !(await confirmDialog({ title: 'Replace the description?', description: 'The current job description will be replaced by a new draft.', confirmLabel: 'Replace' }))) return
    $('[data-jd-source]', form).textContent = 'Writing the description - with AI this can take a few minutes.'
    try {
      const dept = depts.find((x) => String(x.id) === v.department_id)
      const draft = await api.post(`${R}/jd/generate`, {
        title: v.title, department: dept?.name || null, location: v.location || null, remote_ok: form.elements.remote_ok.checked,
        employment_type: v.employment_type, experience_min: numOrNull(v.experience_min), experience_max: numOrNull(v.experience_max),
        skills: must.get(), skills_preferred: nice.get(), notes: v.notes || null,
      })
      form.elements.description.value = draft.text
      $('[data-jd-source]', form).textContent = draft.source === 'ai'
        ? 'AI draft - review it carefully and edit before saving.' : 'Template draft (AI is off or unavailable) - edit it to fit the role.'
      form.elements.description.focus()
    } catch (err) {
      $('[data-jd-source]', form).textContent = ''
      toast.error('Could not draft the description', err.message)
    }
  }))

  form.addEventListener('submit', async (e) => {
    e.preventDefault()
    setFieldErrors(form, {})
    render($('[data-error]', form), '')
    const v = formData(form)
    const payload = {
      title: v.title, department_id: numOrNull(v.department_id), hiring_manager_id: numOrNull(v.hiring_manager_id), location: v.location || null,
      employment_type: v.employment_type, remote_ok: form.elements.remote_ok.checked, openings: Number(v.openings || 1),
      experience_min: Number(v.experience_min || 0), experience_max: numOrNull(v.experience_max),
      salary_min: numOrNull(v.salary_min), salary_max: numOrNull(v.salary_max),
      skills_required: must.get(), skills_preferred: nice.get(), description: v.description || '',
    }
    const errors = {}
    if (!payload.title) errors.title = 'Enter the role title'
    if (payload.experience_max != null && payload.experience_max < payload.experience_min) errors.experience_max = 'Must be at least the minimum'
    if (payload.salary_min != null && payload.salary_max != null && payload.salary_max < payload.salary_min) errors.salary_max = 'Must be at least the starting budget'
    if (Object.keys(errors).length) return setFieldErrors(form, errors)
    await withBusy($('button[type=submit]', d.el), async () => {
      try {
        const saved = job ? await api.patch(`${R}/jobs/${job.id}`, payload) : await api.post(`${R}/jobs`, payload)
        clearLookups()
        d.close()
        toast.success(job ? 'Requisition updated' : 'Requisition created', job ? '' : 'Submit it for approval when it is ready.')
        done?.(saved)
      } catch (err) {
        setFieldErrors(form, err.fields)
        render($('[data-error]', form), alertBox('error', 'Could not save', err.message))
      }
    })
  })
}

/** Edit the default offer letter template used for new offers. */
async function offerTemplateEditor() {
  const d = openDrawer({ title: 'Offer letter template', description: 'Used as the starting text for every new offer. Each offer can still be edited.',
    body: skeletonRows(6), footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Save template', { icon: 'save', attrs: 'data-save' })}` })
  let tpl
  try { tpl = await api.get(`${R}/offer-template`) } catch (err) { render(d.body, alertBox('error', 'Could not load the template', err.message)); return }
  render(d.body, html`<form class="stack" novalidate data-tpl-form>
    ${field({ label: 'Template text', name: 'body', type: 'textarea', value: tpl.body, required: true, attrs: 'rows="20"' })}
    <div><p class="field-label">Placeholders</p><ul class="reasons mt-2">${Object.entries(tpl.placeholders).map(([k, desc]) => html`<li><span class="mono">{${k}}</span> – ${desc}</li>`)}</ul></div>
    <div data-error></div></form>`)
  const form = $('[data-tpl-form]', d.body)
  $('[data-save]', d.el).addEventListener('click', (e) => withBusy(e.currentTarget, async () => {
    const body = form.elements.body.value.trim()
    if (body.length < 20) return setFieldErrors(form, { body: 'The template is too short' })
    try { await api.put(`${R}/offer-template`, { body }); d.close(); toast.success('Offer template saved') } catch (err) {
      render($('[data-error]', form), alertBox('error', 'Could not save', err.message))
    }
  }))
}

