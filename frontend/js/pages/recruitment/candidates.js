/**
 * Candidate database: search and filters, add a candidate, bulk resume upload
 * (PDF/DOCX), job-portal CSV/Excel import (duplicates merged by email/phone),
 * CSV export and the editable skills list used by resume parsing.
 */
import { api, download, upload } from '../../api.js'
import { $, debounce, formData, html, on, render } from '../../dom.js'
import { timeAgo } from '../../format.js'
import {
  alertBox, avatar, badge, btn, chips, confirmDialog, DataTable, field, filePicker, openDrawer, openModal, setFieldErrors, skeletonRows,
  tagInput, toast, withBusy,
} from '../../ui.js'
import { R, SOURCES, can, clearLookups, heading, numOrNull, openJobs, skillNames, vendorList, years } from './common.js'

export async function candidatesPage(main) {
  const actions = html`
    ${can('export') ? btn('Export CSV', { variant: 'outline', icon: 'download', attrs: 'data-export' }) : ''}
    ${can('update') ? btn('Skills list', { variant: 'outline', icon: 'list', attrs: 'data-skills' }) : ''}
    ${can('create') ? btn('Import from portal', { variant: 'outline', icon: 'file-spreadsheet', attrs: 'data-import' }) : ''}
    ${can('create') ? btn('Upload resumes', { variant: 'outline', icon: 'file-up', attrs: 'data-upload' }) : ''}
    ${can('create') ? btn('Add candidate', { icon: 'user-plus', attrs: 'data-add' }) : ''}`
  render(main, html`${heading('Candidates', 'Every candidate from resumes, job portals, vendors and referrals - de-duplicated by email and phone.', actions, '#/recruitment/candidates')}
    <div data-table>${skeletonRows(6)}</div>`)
  // Wire the header actions first, so they work while the list is still loading.
  let table = null
  const reload = () => table?.load({ resetPage: true })
  $('[data-add]', main)?.addEventListener('click', () => candidateForm(null, (c) => { location.hash = `#/recruitment/candidates/${c.id}` }))
  $('[data-upload]', main)?.addEventListener('click', () => importDialog('resumes', reload))
  $('[data-import]', main)?.addEventListener('click', () => importDialog('portal', reload))
  $('[data-skills]', main)?.addEventListener('click', skillsDrawer)
  $('[data-export]', main)?.addEventListener('click', (e) => withBusy(e.currentTarget, () =>
    download(`${R}/candidates/export`, 'candidates.csv').catch((err) => toast.error('Export failed', err.message))))

  const vendors = await vendorList().catch(() => [])
  const filters = { q: '', skill: '', source: '', vendor_id: '', min_experience: '', location: '' }
  const toolbar = html`<div class="grow"><label class="sr-only" for="cand-q">Search candidates</label>
      <input class="input" type="search" id="cand-q" data-filter="q" placeholder="Name, email, phone, title, company or skill…"></div>
    <label class="sr-only" for="cand-skill">Skill</label><input class="input narrow" id="cand-skill" data-filter="skill" placeholder="Skill">
    <label class="sr-only" for="cand-exp">Minimum experience</label><input class="input narrow" type="number" min="0" step="1" id="cand-exp" data-filter="min_experience" placeholder="Min yrs">
    <label class="sr-only" for="cand-loc">Location</label><input class="input narrow" id="cand-loc" data-filter="location" placeholder="City">
    <label class="sr-only" for="cand-source">Source</label><select class="select" id="cand-source" data-filter="source"><option value="">All sources</option>
      ${Object.entries(SOURCES).map(([v, l]) => html`<option value="${v}">${l}</option>`)}</select>
    ${vendors.length ? html`<label class="sr-only" for="cand-vendor">Vendor</label><select class="select" id="cand-vendor" data-filter="vendor_id"><option value="">All vendors</option>
      ${vendors.map((v) => html`<option value="${v.id}">${v.name}</option>`)}</select>` : ''}`
  table = new DataTable($('[data-table]', main), {
    caption: 'Candidates', pageSize: 20, toolbar, sort: { key: 'created_at', order: 'desc' },
    fetch: (p) => api.get(`${R}/candidates`, { ...p, ...filters }),
    onRowClick: (c) => { location.hash = `#/recruitment/candidates/${c.id}` },
    empty: { icon: 'users', title: 'No candidates found', description: 'Change the filters, or add candidates by uploading resumes.' },
    columns: [
      { key: 'name', header: 'Candidate', sortable: true, render: (c) => html`<div class="person">${avatar(c.full_name)}<div class="min-w-0">
        <a class="bold" href="#/recruitment/candidates/${c.id}">${c.full_name}</a>
        <p class="muted text-xs truncate">${[c.current_title, c.current_company].filter(Boolean).join(' at ') || 'Title not stated'}</p></div></div>` },
      { key: 'experience', header: 'Experience', sortable: true, render: (c) => years(c.total_experience) },
      { key: 'skills', header: 'Skills', render: (c) => (c.skills.length ? chips(c.skills, { limit: 4 }) : html`<span class="muted">—</span>`) },
      { key: 'location', header: 'Location', render: (c) => c.location || '—' },
      { key: 'source', header: 'Source', render: (c) => html`${badge(SOURCES[c.source] || c.source, 'outline')}${c.vendor ? html`<p class="muted text-xs">${c.vendor.name}</p>` : c.source_detail ? html`<p class="muted text-xs">${c.source_detail}</p>` : ''}` },
      { key: 'application_count', header: 'Jobs', render: (c) => c.application_count || '—' },
      { key: 'created_at', header: 'Added', sortable: true, render: (c) => timeAgo(c.created_at) },
    ],
  })
  on(main, 'input', 'input[data-filter]', debounce((e) => { filters[e.target.dataset.filter] = e.target.value.trim(); reload() }, 300))
  on(main, 'change', 'select[data-filter]', (e, s) => { filters[s.dataset.filter] = s.value; reload() })

}

/** Add or edit a candidate. Contact fields are de-duplicated by the server. */
export async function candidateForm(cand, done) {
  const d = openDrawer({
    title: cand ? 'Edit candidate' : 'Add candidate',
    description: cand ? '' : 'Enter at least an email or a phone number. Duplicates are detected automatically.',
    body: skeletonRows(6),
    footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn(cand ? 'Save changes' : 'Add candidate', { type: 'submit', icon: 'save', attrs: 'form="cand-form"' })}`,
  })
  const [vendors, jobs, skills] = await Promise.all([vendorList().catch(() => []), cand ? [] : openJobs().catch(() => []), skillNames().catch(() => [])])
  const masked = cand?.masked
  render(d.body, html`<form id="cand-form" class="stack" novalidate>
    ${field({ label: 'Full name', name: 'full_name', value: cand?.full_name, required: true, attrs: 'maxlength="150"' })}
    ${masked ? alertBox('info', 'Contact details are hidden', 'You need sensitive-data access to see or change email, phone and salary.') : html`<div class="grid-2">
      ${field({ label: 'Email', name: 'email', type: 'email', value: cand?.email, autocomplete: 'off' })}
      ${field({ label: 'Phone', name: 'phone', type: 'tel', value: cand?.phone, autocomplete: 'off' })}</div>`}
    <div class="grid-2">
      ${field({ label: 'Current title', name: 'current_title', value: cand?.current_title, attrs: 'maxlength="150"' })}
      ${field({ label: 'Current company', name: 'current_company', value: cand?.current_company, attrs: 'maxlength="150"' })}
      ${field({ label: 'Location', name: 'location', value: cand?.location, attrs: 'maxlength="120"' })}
      ${field({ label: 'Total experience (years)', name: 'total_experience', type: 'number', value: cand?.total_experience ?? '', attrs: 'min="0" max="50" step="0.5"' })}
      ${masked ? '' : html`${field({ label: 'Current CTC (₹ per year)', name: 'current_salary', type: 'number', value: cand?.current_salary ?? '', attrs: 'min="0" step="10000"' })}
        ${field({ label: 'Expected CTC (₹ per year)', name: 'expected_salary', type: 'number', value: cand?.expected_salary ?? '', attrs: 'min="0" step="10000"' })}`}
      ${field({ label: 'Notice period (days)', name: 'notice_period_days', type: 'number', value: cand?.notice_period_days ?? '', attrs: 'min="0" max="365"' })}
      ${cand ? field({ label: 'Source detail', name: 'source_detail', value: cand?.source_detail, attrs: 'maxlength="120"' }) : field({ label: 'Source', name: 'source', type: 'select', value: 'manual',
        options: Object.entries(SOURCES).filter(([v]) => v !== 'resume_upload').map(([value, label]) => ({ value, label })) })}
      ${field({ label: 'Submitted by vendor', name: 'vendor_id', type: 'select', value: cand?.vendor?.id ?? '', options: [{ value: '', label: 'No vendor' }, ...vendors.map((v) => ({ value: v.id, label: v.name }))] })}
      ${cand ? '' : field({ label: 'Add to job', name: 'job_id', type: 'select', options: [{ value: '', label: 'Not now' }, ...jobs.map((j) => ({ value: j.id, label: `${j.title} (${j.code})` }))] })}
    </div>
    <div data-skills></div><div data-education></div>
    <label class="check-inline"><input type="checkbox" class="checkbox" name="consent" ${cand?.consent_at ? 'checked' : ''}> The candidate agreed to us storing and processing their data for hiring</label>
    <div data-error></div></form>`)
  const form = $('#cand-form', d.body)
  const skillTags = tagInput($('[data-skills]', form), { label: 'Skills', name: 'skills', value: cand?.skills || [], suggestions: skills })
  const eduTags = tagInput($('[data-education]', form), { label: 'Education', name: 'education', value: cand?.education || [], placeholder: 'e.g. B.Tech, Computer Science' })
  form.addEventListener('submit', (e) => {
    e.preventDefault()
    setFieldErrors(form, {})
    const v = formData(form)
    const payload = {
      full_name: v.full_name, current_title: v.current_title || null, current_company: v.current_company || null, location: v.location || null,
      total_experience: numOrNull(v.total_experience), notice_period_days: numOrNull(v.notice_period_days), vendor_id: numOrNull(v.vendor_id),
      skills: skillTags.get(), education: eduTags.get(), consent: form.elements.consent.checked,
    }
    if (!masked) Object.assign(payload, { email: v.email || null, phone: v.phone || null, current_salary: numOrNull(v.current_salary), expected_salary: numOrNull(v.expected_salary) })
    if (cand) payload.source_detail = v.source_detail || null
    else Object.assign(payload, { source: v.source, job_id: numOrNull(v.job_id) })
    const errors = {}
    if (!payload.full_name) errors.full_name = 'Enter the candidate\'s name'
    if (!cand && !payload.email && !payload.phone) errors.email = 'Enter an email or a phone number'
    if (Object.keys(errors).length) return setFieldErrors(form, errors)
    withBusy($('button[type=submit]', d.el), async () => {
      try {
        const saved = cand ? await api.patch(`${R}/candidates/${cand.id}`, payload) : await api.post(`${R}/candidates`, payload)
        d.close()
        toast.success(cand ? 'Candidate updated' : 'Candidate added', saved.full_name)
        done?.(saved)
      } catch (err) {
        setFieldErrors(form, err.fields)
        render($('[data-error]', form), alertBox('error', err.status === 409 ? 'Possible duplicate' : 'Could not save', err.message))
      }
    })
  })
}

/** Bulk resume upload ('resumes') or job-portal CSV/Excel import ('portal'). */
async function importDialog(kind, onDone) {
  const resumes = kind === 'resumes'
  const m = openModal({
    title: resumes ? 'Upload resumes' : 'Import from a job portal', size: 'lg',
    description: resumes
      ? 'PDF or Word resumes, up to 25 at a time. Name, contact, skills, experience and education are extracted automatically - check them afterwards.'
      : 'A CSV or Excel export from Naukri, LinkedIn, Indeed or similar. Columns like Name, Email, Phone, Skills and Experience are recognised.',
    body: skeletonRows(4),
    footer: html`${btn('Close', { variant: 'outline', attrs: 'data-close' })}${btn(resumes ? 'Upload and parse' : 'Import', { icon: 'cloud-upload', attrs: 'data-go' })}`,
  })
  const [jobs, vendors] = await Promise.all([openJobs().catch(() => []), vendorList().catch(() => [])])
  render(m.body, html`<form class="stack" novalidate data-import-form>
    <div data-picker></div>
    <div class="grid-2">
      ${field({ label: 'Add to job (optional)', name: 'job_id', type: 'select', options: [{ value: '', label: 'Just add to the database' }, ...jobs.map((j) => ({ value: j.id, label: `${j.title} (${j.code})` }))],
        hint: 'Candidates are added to the Applied stage and scored.' })}
      ${field({ label: 'Submitted by vendor (optional)', name: 'vendor_id', type: 'select', options: [{ value: '', label: 'No vendor' }, ...vendors.filter((v) => v.is_active).map((v) => ({ value: v.id, label: v.name }))] })}
      ${field({ label: resumes ? 'Source detail (optional)' : 'Portal name', name: 'source_detail', placeholder: resumes ? 'e.g. Campus drive, Referral' : 'e.g. Naukri', attrs: 'maxlength="120"' })}
    </div>
    <div data-progress></div><div data-result aria-live="polite"></div></form>`)
  const form = $('[data-import-form]', m.body)
  const picker = filePicker($('[data-picker]', form), resumes
    ? { accept: ['pdf', 'docx', 'txt'], multiple: true, maxSizeMB: 10, maxFiles: 25, label: 'Choose resumes' }
    : { accept: ['csv', 'xlsx'], multiple: false, maxSizeMB: 10, label: 'Choose a CSV or Excel file' })
  $('[data-go]', m.el).addEventListener('click', (e) => withBusy(e.currentTarget, async () => {
    const files = picker.files()
    const result = $('[data-result]', form)
    if (!files.length) { render(result, alertBox('error', picker.hasErrors() ? 'Remove the files that cannot be used' : 'Choose at least one file')); return }
    const v = formData(form)
    const fd = new FormData()
    for (const f of files) fd.append(resumes ? 'files' : 'file', f)
    if (v.job_id) fd.append('job_id', v.job_id)
    if (v.vendor_id) fd.append('vendor_id', v.vendor_id)
    if (v.source_detail) fd.append('source_detail', v.source_detail)
    const progress = $('[data-progress]', form)
    render(progress, html`<div class="progress" role="progressbar" aria-label="Uploading" aria-valuemin="0" aria-valuemax="100" aria-valuenow="0"><div class="progress-bar"></div></div>`)
    try {
      const s = await upload(`${R}/candidates/${resumes ? 'upload-resumes' : 'import'}`, fd, (pct) => {
        $('.progress-bar', progress).className = `progress-bar pct-${Math.round(pct / 5) * 5}` // width via CSS classes (strict CSP)
        $('.progress', progress).setAttribute('aria-valuenow', pct)
      })
      render(progress, '')
      picker.clear()
      clearLookups()
      render(result, html`${alertBox(s.created + s.merged ? 'success' : 'warning', `${s.created} new, ${s.merged} merged with existing candidates`,
        html`${s.added_to_job ? html`<p>${s.added_to_job} added to the job and scored.</p>` : ''}
        ${s.merged ? html`<p>Duplicates (same email or phone) were merged - nothing HR already entered was overwritten.</p>` : ''}`)}
        ${s.failed.length ? alertBox('error', `${s.failed.length} could not be imported`, html`<ul class="reasons">${s.failed.map((f) => html`<li><strong>${f.file || `Row ${f.row}`}</strong>: ${f.error}</li>`)}</ul>`) : ''}`)
      onDone?.()
    } catch (err) {
      render(progress, '')
      render(result, alertBox('error', 'Import failed', err.message))
    }
  }))
}

/** The editable skills list used to extract skills from resumes. */
async function skillsDrawer() {
  const d = openDrawer({ title: 'Skills list', description: 'Resume parsing looks for these skills and their other spellings (aliases). Add the skills your roles need.', body: skeletonRows(6) })
  const draw = async () => {
    let skills
    try { skills = await api.get(`${R}/skills`) } catch (err) { render(d.body, alertBox('error', 'Skills unavailable', err.message)); return }
    render(d.body, html`<form class="card card-pad stack-sm mb-6" novalidate data-skill-form>
        <h3 class="card-title">Add a skill</h3>
        <div class="grid-2">${field({ label: 'Skill', name: 'name', required: true, attrs: 'maxlength="80"' })}
          ${field({ label: 'Category', name: 'category', value: 'general', attrs: 'maxlength="40"' })}</div>
        ${field({ label: 'Other spellings', name: 'aliases', hint: 'Comma separated, e.g. "reactjs, react.js"' })}
        <div>${btn('Add skill', { type: 'submit', size: 'sm', icon: 'plus' })}</div></form>
      <p class="muted text-sm mb-4">${skills.length} skills</p>
      <ul class="list-divided">${skills.map((s) => html`<li class="list-row"><div class="flex-1 min-w-0"><p class="bold">${s.name} ${badge(s.category, 'outline')}</p>
        ${s.aliases.length ? html`<p class="muted text-xs">Also: ${s.aliases.join(', ')}</p>` : ''}</div>
        ${btn(`Remove ${s.name}`, { variant: 'ghost', size: 'sm', icon: 'trash-2', iconOnly: true, attrs: `data-del-skill="${s.id}"` })}</li>`)}</ul>`)
    const form = $('[data-skill-form]', d.body)
    form.addEventListener('submit', (e) => {
      e.preventDefault()
      const v = formData(form)
      if (!v.name) return setFieldErrors(form, { name: 'Enter a skill' })
      withBusy($('button[type=submit]', form), async () => {
        try {
          await api.post(`${R}/skills`, { name: v.name, category: v.category || 'general', aliases: v.aliases.split(',').map((x) => x.trim()).filter(Boolean) })
          clearLookups()
          toast.success('Skill added', 'Use "Re-scan skills" on a candidate to apply it to existing resumes.')
          draw()
        } catch (err) { setFieldErrors(form, { name: err.message }) }
      })
    })
  }
  on(d.body, 'click', '[data-del-skill]', async (e, b) => {
    if (!(await confirmDialog({ title: 'Remove this skill?', description: 'Existing candidates keep it; new resumes will not be matched for it.', confirmLabel: 'Remove', danger: true }))) return
    try { await api.delete(`${R}/skills/${b.dataset.delSkill}`); clearLookups(); toast.success('Skill removed'); draw() } catch (err) { toast.error('Could not remove', err.message) }
  })
  draw()
}
