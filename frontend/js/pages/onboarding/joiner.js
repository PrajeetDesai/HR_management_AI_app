/**
 * Joiner detail: a horizontal stepper (Documents -> Verification -> Employee record -> IT
 * -> Project -> Induction -> Complete) and a tab for each step.
 * Every decision (verify, reject, pass, complete) is an explicit click by a person.
 */
import { api, download, upload } from '../../api.js'
import { auth } from '../../auth.js'
import { $, formData, html, on, render } from '../../dom.js'
import { formatBytes, formatDate, formatDateTime, titleCase } from '../../format.js'
import {
  alertBox, badge, btn, confirmDialog, descriptionList, emptyState, field, fileUpload, ico, openDrawer, openModal, progressBar,
  scrollBox, setFieldErrors, skeletonRows, stepper, tabs, toast, withBusy,
} from '../../ui.js'
import {
  CHECK_ICONS, DOC_TYPES, O, STEP_ICONS, TASK_STATUSES, can, docStatusBadge, heading, joinerStatusBadge, lookups, managerChoice, numOrNull,
  onboardingUsers, suggestionBadge,
} from './common.js'

/** Render into a fresh child of a (persistent) tab panel, so re-renders never stack event listeners. */
function fresh(panel, content) {
  render(panel, html`<div data-root>${content}</div>`)
  return $('[data-root]', panel)
}

const METHOD = { pdf_text: 'Text read from PDF', ocr: 'Read with OCR', docx: 'Text read from Word file', text: 'Text file', none: 'Not read automatically' }

export async function joinerPage(main, { id }, query = {}) {
  let j
  try { j = await api.get(`${O}/${id}`) } catch (err) {
    render(main, emptyState({ icon: 'user', title: 'Joiner not found', description: err.message,
      action: html`<a class="btn btn-outline" href="#/onboarding">${ico('arrow-left')}Back to onboarding</a>` }))
    return
  }
  let revealed = false
  let currentTab = query.tab || j.current_step
  render(main, html`<a class="back-link" href="#/onboarding">${ico('arrow-left')}All joiners</a><div data-head></div>
    <section class="card card-pad mb-6"><div class="stepper-scroll" data-stepper ${scrollBox('Onboarding steps')}></div></section><div data-tabs></div>`)
  const editable = () => j.status === 'in_progress' && can('update')

  const drawHead = () => {
    const allButComplete = j.steps.filter((s) => s.id !== 'complete').every((s) => s.done)
    render($('[data-head]', main), html`
      ${heading(j.full_name, '', html`
        ${editable() ? btn('Edit details', { variant: 'outline', icon: 'pencil', attrs: 'data-edit' }) : ''}
        ${can('view_sensitive') ? btn(revealed ? 'Hide IDs' : 'Reveal IDs', { variant: 'ghost', icon: revealed ? 'eye-off' : 'eye', attrs: 'data-reveal' }) : ''}
        ${editable() && allButComplete ? btn('Mark onboarding complete', { variant: 'success', icon: 'badge-check', attrs: 'data-complete' }) : ''}
        ${editable() && !j.employee ? btn('Cancel onboarding', { variant: 'ghost', icon: 'circle-x', attrs: 'data-cancel' }) : ''}
        ${j.status !== 'in_progress' && can('update') ? btn('Reopen', { variant: 'outline', icon: 'undo-2', attrs: 'data-reopen' }) : ''}`, '#/onboarding')}
      <div class="page-meta flex wrap items-center gap-3 mb-4">${joinerStatusBadge(j.status)}
        <span class="muted">${j.designation}${j.department ? ` · ${j.department.name}` : ''} · joining ${formatDate(j.joining_date)}</span>
        ${j.employee ? html`<a class="mono" href="#/employees/${j.employee.id}">${j.employee.employee_code}</a>` : ''}
        ${j.candidate_id && auth.can('recruitment') ? html`<a class="text-sm flex items-center gap-1" href="#/recruitment/candidates/${j.candidate_id}">${ico('briefcase')}Recruitment profile</a>` : ''}</div>
      <div class="page-progress mb-6">${progressBar(j.percent, { label: 'Onboarding progress' })}</div>`)
    render($('[data-stepper]', main), stepper(j.steps.map((s) => ({
      title: s.label, description: s.detail,
      status: s.done ? 'complete' : s.id === j.current_step && j.status === 'in_progress' ? 'current' : 'upcoming',
    })), { horizontal: true }))
  }

  const refresh = (next) => { if (next) j = next; drawHead(); t.select(currentTab) }
  const reload = async () => refresh(await api.get(`${O}/${id}`, revealed ? { reveal: true } : undefined))

  const head = $('[data-head]', main)
  on(head, 'click', '[data-edit]', () => detailsForm(j, refresh))
  on(head, 'click', '[data-reveal]', (e, b) => withBusy(b, async () => {
    try { revealed = !revealed; await reload() } catch (err) { revealed = false; toast.error('Cannot reveal', err.message) }
  }))
  on(head, 'click', '[data-complete]', async (e, b) => {
    if (!(await confirmDialog({ title: `Complete ${j.full_name}'s onboarding?`, description: 'HR, the manager and the new employee are notified.', confirmLabel: 'Mark complete' }))) return
    withBusy(b, async () => {
      try { currentTab = 'complete'; refresh(await api.post(`${O}/${id}/complete`, {})); toast.success('Onboarding complete', `Welcome aboard, ${j.full_name}!`) } catch (err) { toast.error('Not complete yet', err.message) }
    })
  })
  on(head, 'click', '[data-cancel]', async () => {
    if (!(await confirmDialog({ title: 'Cancel this onboarding?', description: 'Use this when the person is not joining. You can reopen it later.', confirmLabel: 'Cancel onboarding', danger: true }))) return
    try { refresh(await api.post(`${O}/${id}/cancel`, {})); toast.success('Onboarding cancelled') } catch (err) { toast.error('Could not cancel', err.message) }
  })
  on(head, 'click', '[data-reopen]', async () => {
    try { refresh(await api.post(`${O}/${id}/reopen`, {})); toast.success('Onboarding reopened') } catch (err) { toast.error('Could not reopen', err.message) }
  })

  // ---- Documents ---------------------------------------------------------------------
  const documents = async (panel) => {
    const root = fresh(panel, html`<div class="split">
      <div class="stack" data-docs></div>
      <div class="stack">
        <section class="card"><div class="card-header"><div><h2 class="card-title">Required documents</h2>
          <p class="card-desc">Checks compare each document with the details below.</p></div></div>
          <div class="card-body"><div class="doc-slots">${j.required_documents.map((r) => html`<div class="doc-slot">${ico(r.status === 'verified' ? 'circle-check' : 'file-text')}
            <span class="flex-1">${r.label}</span>${docStatusBadge(r.status)}</div>`)}</div></div></section>
        <section class="card"><div class="card-header"><h2 class="card-title">Details to match</h2>
          ${editable() ? btn('Edit', { variant: 'ghost', size: 'sm', icon: 'pencil', attrs: 'data-edit-details' }) : ''}</div>
          <div class="card-body">${descriptionList([['Name', j.full_name], ['Date of birth', j.date_of_birth && formatDate(j.date_of_birth)],
            ['Aadhaar', j.aadhaar_number && html`<span class="mono">${j.aadhaar_number}</span>`], ['PAN', j.pan_number && html`<span class="mono">${j.pan_number}</span>`]])}
            ${!j.aadhaar_number || !j.pan_number || !j.date_of_birth ? html`<p class="muted text-xs mt-4">Add the missing details so the ID checks can run.</p>` : ''}</div></section>
        ${can('create') && j.status === 'in_progress' ? html`<section class="card"><div class="card-header"><h2 class="card-title">Upload</h2></div><div class="card-body stack-sm">
          <label class="field-label" for="doc-type">Document type</label><select class="select" id="doc-type" data-doc-type>${DOC_TYPES.map((d) => html`<option value="${d.value}">${d.label}</option>`)}</select>
          <div data-upload></div><div data-ocr></div></div></section>` : ''}
      </div></div>`)
    const list = $('[data-docs]', root)
    render(list, j.documents.length ? html`${[...j.documents].reverse().map((d) => html`<article class="doc-card ${d.suggestion === 'mismatch' && d.status === 'pending' ? 'mismatch' : ''}">
        <div class="offer-head"><div class="min-w-0"><p class="bold">${d.label}</p><p class="muted text-xs truncate">${d.original_filename} · ${formatBytes(d.size_bytes)} · ${METHOD[d.extraction_method] || d.extraction_method}</p></div>
          <span class="flex wrap gap-2">${d.status === 'pending' ? suggestionBadge(d.suggestion) : ''}${docStatusBadge(d.status)}</span></div>
        <ul class="check-list mt-4">${d.checks.map((c) => html`<li class="check-row ${c.status}">${ico(CHECK_ICONS[c.status])}<span><strong>${c.label}:</strong> ${c.detail}</span></li>`)}</ul>
        ${d.review_note ? html`<p class="text-sm mt-2"><strong>HR note:</strong> ${d.review_note}</p>` : ''}
        ${d.reviewed_by ? html`<p class="muted text-xs mt-2">${titleCase(d.status)} by ${d.reviewed_by.full_name} · ${formatDateTime(d.reviewed_at)}</p>` : ''}
        ${d.text_preview ? html`<details class="mt-2"><summary>Text read from the document (ID numbers hidden)</summary><pre class="resume-text pre mt-2">${d.text_preview}</pre></details>` : ''}
        <div class="toolbar mt-4">
          ${btn(`Download ${d.original_filename}`, { variant: 'ghost', size: 'sm', icon: 'download', attrs: html`data-download="${d.id}" data-name="${d.original_filename}"` })}
          ${editable() && d.status !== 'verified' ? btn('Verify', { size: 'sm', variant: 'success', icon: 'check', attrs: html`data-verify="${d.id}" aria-label="Verify ${d.label}"` }) : ''}
          ${editable() && d.status !== 'rejected' ? btn('Reject', { size: 'sm', variant: 'outline', icon: 'x', attrs: html`data-reject="${d.id}" aria-label="Reject ${d.label}"` }) : ''}
          ${editable() && d.status !== 'verified' ? btn(`Delete ${d.original_filename}`, { size: 'sm', variant: 'ghost', icon: 'trash-2', iconOnly: true, attrs: html`data-del="${d.id}"` }) : ''}
        </div></article>`)}`
      : html`<div class="card">${emptyState({ icon: 'file-text', title: 'No documents yet', description: 'Upload the Aadhaar card, PAN card, certificates and experience letters.', compact: true })}</div>`)

    const up = $('[data-upload]', root)
    if (up) {
      fileUpload(up, { accept: ['pdf', 'docx', 'png', 'jpg', 'jpeg'], maxSizeMB: 10, label: 'Upload a document', onUpload: async (file, progress) => {
        const fd = new FormData()
        fd.append('file', file)
        fd.append('doc_type', $('[data-doc-type]', root).value)
        const doc = await upload(`${O}/${id}/documents`, fd, progress)
        toast[doc.suggestion === 'mismatch' ? 'warning' : 'success'](doc.suggestion === 'mismatch' ? 'Uploaded - mismatch found' : 'Document uploaded',
          doc.suggestion === 'mismatch' ? 'Check the flagged details before verifying.' : doc.label)
        await reload()
      } })
      api.get(`${O}/ocr-status`).then((s) => render($('[data-ocr]', root), s.available ? html`<p class="muted text-xs">${ico('scan-text')} OCR is on: scanned images are read automatically.</p>`
        : alertBox('info', 'OCR not available', 'Images and scanned PDFs can\'t be read on this server, so check them by eye. Text PDFs and Word files are still checked.'))).catch(() => {})
    }
    on(root, 'click', '[data-edit-details]', () => detailsForm(j, refresh))
    on(root, 'click', '[data-download]', (e, b) => download(`${O}/documents/${b.dataset.download}/download`, b.dataset.name).catch((err) => toast.error('Download failed', err.message)))
    on(root, 'click', '[data-verify]', (e, b) => withBusy(b, async () => {
      const doc = j.documents.find((d) => String(d.id) === b.dataset.verify)
      if (doc.suggestion === 'mismatch' && !(await confirmDialog({ title: 'Verify despite the mismatch?', description: 'The automatic checks found differences. Verify only if you have checked the original document.', confirmLabel: 'Verify anyway' }))) return
      try { refresh(await api.post(`${O}/documents/${b.dataset.verify}/review`, { decision: 'verified' })); toast.success('Document verified') } catch (err) { toast.error('Not verified', err.message) }
    }))
    on(root, 'click', '[data-reject]', (e, b) => rejectDialog(b.dataset.reject))
    on(root, 'click', '[data-del]', async (e, b) => {
      if (!(await confirmDialog({ title: 'Delete this document?', description: 'The file is permanently removed.', confirmLabel: 'Delete', danger: true }))) return
      try { await api.delete(`${O}/documents/${b.dataset.del}`); toast.success('Document deleted'); reload() } catch (err) { toast.error('Could not delete', err.message) }
    })
  }

  const rejectDialog = (docId) => {
    const m = openModal({ title: 'Reject document', size: 'sm', description: 'The joiner will need to provide it again.',
      body: html`<form class="stack" novalidate data-reject-form>${field({ label: 'Reason', name: 'note', type: 'textarea', required: true, placeholder: 'e.g. Name doesn\'t match; photo unclear', attrs: 'rows="3"' })}</form>`,
      footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Reject document', { variant: 'danger', icon: 'x', attrs: 'data-go' })}` })
    $('[data-go]', m.el).addEventListener('click', (e) => withBusy(e.currentTarget, async () => {
      const form = $('[data-reject-form]', m.el)
      const note = formData(form).note
      if (!note) return setFieldErrors(form, { note: 'Explain why it is rejected' })
      try { const next = await api.post(`${O}/documents/${docId}/review`, { decision: 'rejected', note }); m.close(); refresh(next); toast.success('Document rejected') } catch (err) { setFieldErrors(form, { note: err.message }) }
    }))
  }

  // ---- Checklists (technical + IT) ---------------------------------------------------------
  const taskList = (category, canEdit) => {
    const items = j.tasks.filter((t) => t.category === category)
    return html`<div>${items.map((t) => {
      const done = ['done', 'not_applicable'].includes(t.status)
      return html`<div class="task-row ${done ? 'done' : ''}">
        <span class="task-title">${t.title}${t.done_by ? html`<span class="block muted text-xs">${titleCase(t.status)} by ${t.done_by.full_name} · ${formatDate(t.done_at)}</span>` : ''}</span>
        ${canEdit ? html`<span><label class="sr-only" for="task-${t.id}">Status of ${t.title}</label><select class="select" id="task-${t.id}" data-task-status="${t.id}">
          ${TASK_STATUSES.map((s) => html`<option value="${s.value}" ${s.value === t.status ? 'selected' : ''}>${s.label}</option>`)}</select></span>
          <span><label class="sr-only" for="note-${t.id}">Notes for ${t.title}</label><input class="input" id="note-${t.id}" data-task-notes="${t.id}" value="${t.notes}" placeholder="${category === 'it' ? 'Notes (e.g. asset tag, email ID)' : 'Notes'}"></span>
          ${can('update') ? btn(`Remove ${t.title}`, { variant: 'ghost', size: 'sm', icon: 'trash-2', iconOnly: true, attrs: html`data-task-del="${t.id}"` }) : html`<span></span>`}`
        : html`<span>${badge(TASK_STATUSES.find((s) => s.value === t.status)?.label || t.status, done ? 'success' : 'outline')}</span><span class="muted text-sm">${t.notes || ''}</span><span></span>`}
      </div>`
    })}${!items.length ? html`<p class="muted text-sm">No items yet.</p>` : ''}</div>
    ${canEdit ? html`<form class="inline-form mt-4" novalidate data-add-task="${category}">${field({ label: 'Add an item', name: 'title', placeholder: category === 'it' ? 'e.g. Second monitor' : 'e.g. Code walkthrough', attrs: 'maxlength="150"' })}
      ${btn('Add', { type: 'submit', variant: 'outline', icon: 'plus' })}</form>` : ''}`
  }
  const bindTasks = (root) => {
    on(root, 'change', '[data-task-status]', async (e, sel) => {
      try { refresh(await api.patch(`${O}/tasks/${sel.dataset.taskStatus}`, { status: sel.value })); toast.success('Checklist updated') } catch (err) { toast.error('Not updated', err.message); reload() }
    })
    on(root, 'change', '[data-task-notes]', async (e, input) => {
      try { j = await api.patch(`${O}/tasks/${input.dataset.taskNotes}`, { notes: input.value.trim() }); toast.success('Note saved') } catch (err) { toast.error('Note not saved', err.message) }
    })
    on(root, 'click', '[data-task-del]', async (e, b) => {
      try { refresh(await api.delete(`${O}/tasks/${b.dataset.taskDel}`)) } catch (err) { toast.error('Could not remove', err.message) }
    })
    on(root, 'submit', '[data-add-task]', async (e, form) => {
      e.preventDefault()
      const title = formData(form).title
      if (!title) return setFieldErrors(form, { title: 'Enter the item' })
      try { refresh(await api.post(`${O}/${id}/tasks`, { category: form.dataset.addTask, title })) } catch (err) { setFieldErrors(form, { title: err.message }) }
    })
  }

  // ---- Verification: documents + technical validation -------------------------------------------
  const verification = async (panel) => {
    const users = can('update') ? await onboardingUsers().catch(() => []) : []
    const tech = j.status === 'in_progress' && j.can_edit_technical
    const unverified = j.required_documents.filter((r) => r.status !== 'verified')
    const root = fresh(panel, html`<div class="split">
      <section class="card"><div class="card-header"><div><h2 class="card-title">Technical validation</h2>
        <p class="card-desc">Checklist and remarks by the technical lead${j.technical_lead ? ` (${j.technical_lead.full_name})` : ''}.</p></div>
        ${badge({ pending: 'Pending', passed: 'Passed', failed: 'Failed' }[j.tech_result], { pending: 'warning', passed: 'success', failed: 'danger' }[j.tech_result], { dot: true })}</div>
        <div class="card-body stack">
          ${can('update') && j.status === 'in_progress' ? html`<div class="inline-form">${field({ label: 'Technical lead', name: 'technical_lead_id', type: 'select', value: j.technical_lead?.id ?? '',
            options: [{ value: '', label: 'Not assigned' }, ...users.map((u) => ({ value: u.id, label: `${u.full_name} (${titleCase(u.role)})` }))] })}
            ${btn('Assign', { variant: 'outline', attrs: 'data-assign-lead' })}</div>` : ''}
          ${taskList('technical', tech)}
          ${tech ? html`<form class="stack" novalidate data-tech-form>
            ${field({ label: 'Result', name: 'tech_result', type: 'select', value: j.tech_result, options: [{ value: 'pending', label: 'Pending' }, { value: 'passed', label: 'Passed' }, { value: 'failed', label: 'Failed' }] })}
            ${field({ label: 'Remarks', name: 'tech_remarks', type: 'textarea', value: j.tech_remarks, attrs: 'rows="3"', hint: 'Required if validation failed.' })}
            <div>${btn('Save technical validation', { type: 'submit', icon: 'save' })}</div></form>`
            : j.tech_remarks ? html`<p class="pre text-sm">${j.tech_remarks}</p>` : ''}
        </div></section>
      <section class="card"><div class="card-header"><h2 class="card-title">Documents</h2></div><div class="card-body stack-sm">
        <div class="doc-slots">${j.required_documents.map((r) => html`<div class="doc-slot"><span class="flex-1">${r.label}</span>${docStatusBadge(r.status)}</div>`)}</div>
        ${unverified.length ? html`<p class="muted text-sm">${unverified.length} required document(s) still to verify.</p>${btn('Review documents', { variant: 'outline', size: 'sm', attrs: 'data-go-docs' })}`
          : html`<p class="text-sm text-success">${ico('circle-check')} All required documents verified.</p>`}</div></section></div>`)
    bindTasks(root)
    $('[data-go-docs]', root)?.addEventListener('click', () => t.select('documents'))
    $('[data-assign-lead]', root)?.addEventListener('click', (e) => withBusy(e.currentTarget, async () => {
      try { refresh(await api.patch(`${O}/${id}/technical`, { technical_lead_id: numOrNull($('[name=technical_lead_id]', root).value) })); toast.success('Technical lead assigned', 'They have been notified.') } catch (err) { toast.error('Not assigned', err.message) }
    }))
    $('[data-tech-form]', root)?.addEventListener('submit', (e) => {
      e.preventDefault()
      const v = formData(e.currentTarget)
      withBusy($('button[type=submit]', e.currentTarget), async () => {
        try { refresh(await api.patch(`${O}/${id}/technical`, { tech_result: v.tech_result, tech_remarks: v.tech_remarks })); toast.success('Technical validation saved') } catch (err) { toast.error('Not saved', err.message) }
      })
    })
  }

  // ---- Employee record ---------------------------------------------------------------------------
  const employeeRecord = async (panel) => {
    if (j.employee) {
      fresh(panel, html`<section class="card"><div class="card-header"><h2 class="card-title">${ico('id-card')} Employee record</h2></div><div class="card-body">
        ${descriptionList([['Employee code', html`<span class="mono">${j.employee.employee_code}</span>`], ['Employee', html`<a href="#/employees/${j.employee.id}">${j.employee.full_name}</a>`],
          ['HRMS login', j.has_login ? 'Created - temporary password emailed' : 'Not created']])}
        <p class="muted text-sm mt-4">Verified documents and the offer letter were copied to the employee's documents. ID numbers are stored encrypted.</p></div></section>`)
      return
    }
    if (!can('create')) {
      fresh(panel, html`<div class="card">${emptyState({ icon: 'id-card', title: 'Not created yet', description: 'HR creates the employee record once the documents are verified.', compact: true })}</div>`)
      return
    }
    const root = fresh(panel, skeletonRows(6))
    const unverified = j.required_documents.filter((r) => r.status !== 'verified')
    let defaults
    let lk
    let manager
    try { [defaults, lk, manager] = await Promise.all([api.get(`${O}/${id}/employee-record`), lookups(), managerChoice('Choose', j.manager)]) } catch (err) {
      render(root, alertBox('error', 'Could not load the form', err.message))
      return
    }
    const opts = (list, empty) => [{ value: '', label: empty }, ...list.map((x) => ({ value: x.id, label: x.full_name || x.name }))]
    const ready = !unverified.length && can('create') && auth.can('employees', 'create') && j.status === 'in_progress'
    render(root, html`<section class="card"><div class="card-header"><div><h2 class="card-title">${ico('id-card')} Create the employee record</h2>
        <p class="card-desc">Pre-filled from the joiner, the offer and project tagging. Aadhaar, PAN and CTC are copied encrypted.</p></div></div>
      <div class="card-body">${unverified.length ? alertBox('warning', 'Verify the documents first', `Still to verify: ${unverified.map((r) => r.label).join(', ')}.`) : ''}
      <form class="stack mt-4" novalidate data-emp-form>
        <div class="grid-2">
          ${field({ label: 'Employee code', name: 'employee_code', value: defaults.employee_code, hint: 'Generated from the format in Settings. Change it only if you must.', attrs: 'maxlength="30"' })}
          ${field({ label: 'Joining date', name: 'joining_date', type: 'date', value: defaults.joining_date, required: true })}
          ${field({ label: 'First name', name: 'first_name', value: defaults.first_name, required: true })}${field({ label: 'Last name', name: 'last_name', value: defaults.last_name })}
          ${field({ label: 'Work email', name: 'email', type: 'email', value: defaults.email, required: true, hint: 'Use the company email ID from the IT checklist if it exists.' })}
          ${field({ label: 'Phone', name: 'phone', type: 'tel', value: defaults.phone })}
          ${field({ label: 'Date of birth', name: 'date_of_birth', type: 'date', value: defaults.date_of_birth })}
          ${field({ label: 'Gender', name: 'gender', type: 'select', value: defaults.gender ?? '', options: [{ value: '', label: 'Not specified' }, ...['female', 'male', 'other', 'undisclosed'].map((g) => ({ value: g, label: titleCase(g) }))] })}
          ${field({ label: 'Department', name: 'department_id', type: 'select', value: defaults.department_id ?? '', options: opts(lk.departments, 'Choose') })}
          ${field({ label: 'Designation', name: 'designation_id', type: 'select', value: defaults.designation_id ?? '', options: opts(lk.designations, 'Choose') })}
          ${field({ label: 'Site', name: 'site_id', type: 'select', value: defaults.site_id ?? '', options: opts(lk.sites, 'Choose') })}
          ${field({ label: 'Project', name: 'project_id', type: 'select', value: defaults.project_id ?? '', options: opts(lk.projects, 'Choose') })}
          ${field({ label: 'Reporting manager', name: 'manager_id', type: 'select', value: defaults.manager_id ?? '', options: manager.options })}
        </div>
        ${auth.can('users', 'create') ? html`<label class="check-inline"><input type="checkbox" class="checkbox" name="create_login" checked> Create an HRMS login and email a temporary password</label>` : ''}
        <div data-error></div>
        <div>${btn('Create employee record', { type: 'submit', icon: 'id-card', attrs: ready ? '' : 'disabled' })}</div></form></div></section>`)
    const form = $('[data-emp-form]', root)
    manager.bind($('[name=manager_id]', form))
    form.addEventListener('submit', (e) => {
      e.preventDefault()
      setFieldErrors(form, {})
      const v = formData(form)
      const errors = {}
      if (!v.first_name) errors.first_name = 'Enter the first name'
      if (!v.email) errors.email = 'Enter the email'
      if (!v.joining_date) errors.joining_date = 'Pick the joining date'
      if (Object.keys(errors).length) return setFieldErrors(form, errors)
      withBusy($('button[type=submit]', form), async () => {
        try {
          const out = await api.post(`${O}/${id}/employee-record`, {
            employee_code: v.employee_code || null, first_name: v.first_name, last_name: v.last_name || null, email: v.email, phone: v.phone || null,
            date_of_birth: v.date_of_birth || null, gender: v.gender || null, joining_date: v.joining_date,
            department_id: numOrNull(v.department_id), designation_id: numOrNull(v.designation_id), site_id: numOrNull(v.site_id),
            project_id: numOrNull(v.project_id), manager_id: numOrNull(v.manager_id), create_login: Boolean(form.elements.create_login?.checked),
          })
          await reload()
          toast.success('Employee record created', out.employee_code)
          if (out.login_email) loginCreated(out)
        } catch (err) {
          setFieldErrors(form, err.fields)
          render($('[data-error]', form), alertBox('error', 'Employee record not created', err.message))
        }
      })
    })
  }

  const loginCreated = (out) => openModal({ title: 'HRMS login created', size: 'sm',
    body: html`<div class="stack"><p>Employee code <strong class="mono">${out.employee_code}</strong> · login <strong>${out.login_email}</strong></p>
      ${out.temporary_password ? html`${alertBox('warning', 'Email is switched off', 'Give this temporary password to the employee securely. It is shown only once.')}
        <p class="secret">${out.temporary_password}</p>` : html`<p class="muted">A temporary password was emailed to the employee. They should change it after signing in.</p>`}</div>`,
    footer: btn('Done', { attrs: 'data-close' }) })

  // ---- IT ---------------------------------------------------------------------------------------
  const it = (panel) => {
    const root = fresh(panel, html`<section class="card"><div class="card-header"><div><h2 class="card-title">${ico('laptop')} IT coordination</h2>
      <p class="card-desc">Laptop, email ID and system access. Set each item's status and note asset tags or IDs.</p></div></div>
      <div class="card-body">${taskList('it', editable())}</div></section>`)
    bindTasks(root)
  }

  // ---- Project tagging --------------------------------------------------------------------------
  const project = async (panel) => {
    const root = fresh(panel, skeletonRows(3))
    const [lk, manager] = await Promise.all([lookups(), managerChoice('Choose', j.manager)])
    const opts = (list, empty) => [{ value: '', label: empty }, ...list.map((x) => ({ value: x.id, label: x.full_name || x.name }))]
    render(root, html`<section class="card"><div class="card-header"><div><h2 class="card-title">${ico('briefcase')} Project tagging</h2>
      <p class="card-desc">Assign the reporting manager, and a project or site. ${j.employee ? 'The employee record is updated too.' : ''}</p></div></div>
      <div class="card-body">${editable() ? html`<form class="stack" novalidate data-assign-form><div class="grid-3">
          ${field({ label: 'Project', name: 'project_id', type: 'select', value: j.project?.id ?? '', options: opts(lk.projects, 'No project') })}
          ${field({ label: 'Site', name: 'site_id', type: 'select', value: j.site?.id ?? '', options: opts(lk.sites, 'No site') })}
          ${field({ label: 'Reporting manager', name: 'manager_id', type: 'select', value: j.manager?.id ?? '', options: manager.options })}</div>
        <div>${btn('Save assignment', { type: 'submit', icon: 'save' })}</div></form>`
        : descriptionList([['Project', j.project?.name], ['Site', j.site?.name], ['Reporting manager', j.manager?.full_name]], 'cols-3')}</div></section>`)
    manager.bind($('[data-assign-form] [name=manager_id]', root))
    $('[data-assign-form]', root)?.addEventListener('submit', (e) => {
      e.preventDefault()
      const v = formData(e.currentTarget)
      if (!v.manager_id || !(v.project_id || v.site_id)) return setFieldErrors(e.currentTarget, { manager_id: !v.manager_id ? 'Choose the reporting manager' : '', project_id: !(v.project_id || v.site_id) ? 'Choose a project or a site' : '' })
      withBusy($('button[type=submit]', e.currentTarget), async () => {
        try { refresh(await api.patch(`${O}/${id}/assignment`, { project_id: numOrNull(v.project_id), site_id: numOrNull(v.site_id), manager_id: numOrNull(v.manager_id) })); toast.success('Assignment saved') } catch (err) { toast.error('Not saved', err.message) }
      })
    })
  }

  // ---- Induction ---------------------------------------------------------------------------------
  const induction = async (panel) => {
    const root = fresh(panel, skeletonRows(3))
    const sessions = can('update') && j.status === 'in_progress' ? await api.get(`${O}/induction/sessions`, { upcoming: true }).catch(() => []) : []
    const available = sessions.filter((s) => !j.induction.some((x) => x.session_id === s.id))
    render(root, html`<section class="card"><div class="card-header"><div><h2 class="card-title">${ico('presentation')} Induction sessions</h2>
      <p class="card-desc">Induction is complete when ${j.full_name.split(' ')[0]} has attended every session they are booked on.</p></div>
      <a class="btn btn-outline btn-sm" href="#/onboarding/induction">${ico('calendar-days')}<span>All sessions</span></a></div>
      <div class="card-body stack">${j.induction.length ? html`<ul class="list-divided">${j.induction.map((s) => html`<li class="list-row wrap">
          <span class="icon-tile tone-info">${ico('presentation')}</span><div class="flex-1 min-w-0"><p class="bold">${s.title}</p>
          <p class="muted text-xs">${formatDateTime(s.starts_at)}${s.location ? ` · ${s.location}` : ''}</p></div>
          ${s.attended === true ? badge('Attended', 'success', { dot: true }) : s.attended === false ? badge('Absent', 'danger', { dot: true }) : badge('Not marked', 'outline')}</li>`)}</ul>`
        : html`<p class="muted text-sm">Not booked on any induction session yet.</p>`}
        ${available.length ? html`<form class="inline-form" novalidate data-book>${field({ label: 'Book on a session', name: 'session_id', type: 'select',
          options: available.map((s) => ({ value: s.id, label: `${s.title} · ${formatDateTime(s.starts_at)}` })) })}${btn('Book', { type: 'submit', variant: 'outline', icon: 'calendar-plus' })}</form>`
          : can('create') && j.status === 'in_progress' ? html`<p class="muted text-xs">No other upcoming sessions. Create one on the Induction page.</p>` : ''}
      </div></section>`)
    $('[data-book]', root)?.addEventListener('submit', (e) => {
      e.preventDefault()
      const sid = formData(e.currentTarget).session_id
      withBusy($('button[type=submit]', e.currentTarget), async () => {
        try { await api.post(`${O}/induction/sessions/${sid}/attendees`, { onboarding_ids: [j.id] }); toast.success('Booked', 'A calendar invite was emailed.'); reload() } catch (err) { toast.error('Not booked', err.message) }
      })
    })
  }

  // ---- Complete + welcome email ------------------------------------------------------------------------
  const complete = (panel) => {
    const root = fresh(panel, html`<div class="split">
      <section class="card"><div class="card-header"><h2 class="card-title">Checklist</h2></div><div class="card-body">
        <ul class="check-list">${j.steps.filter((s) => s.id !== 'complete').map((s) => html`<li class="check-row ${s.done ? 'pass' : 'warn'}">${ico(s.done ? 'circle-check' : 'circle-dashed')}
          <span><strong>${s.label}:</strong> ${s.detail}</span></li>`)}</ul>
        <div class="mt-6">${j.status === 'completed' ? alertBox('success', 'Onboarding complete', `Completed ${formatDateTime(j.completed_at)}.`)
          : editable() ? btn('Mark onboarding complete', { variant: 'success', icon: 'badge-check', attrs: 'data-complete-2' }) : ''}</div></div></section>
      <section class="card"><div class="card-header"><div><h2 class="card-title">${ico('mail')} Welcome email</h2>
        <p class="card-desc">${j.welcome_sent_at ? `Sent ${formatDateTime(j.welcome_sent_at)}.` : 'Drafted for you (AI or template) - edit it, then send.'}</p></div></div>
        <div class="card-body">${can('update') && j.email ? btn(j.welcome_sent_at ? 'Write another' : 'Draft welcome email', { variant: 'outline', icon: 'sparkles', attrs: 'data-welcome' })
          : html`<p class="muted text-sm">${j.email ? '' : 'Add the joiner\'s email address to send a welcome email.'}</p>`}</div></section></div>`)
    $('[data-complete-2]', root)?.addEventListener('click', () => $('[data-complete]', main)?.click())
    $('[data-welcome]', root)?.addEventListener('click', welcomeComposer)
  }

  const welcomeComposer = async () => {
    const m = openModal({ title: 'Welcome email', size: 'lg', description: `To ${j.email}. Nothing is sent until you select Send.`, body: skeletonRows(5),
      footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Send email', { icon: 'send', attrs: 'data-send' })}` })
    let draft
    try { draft = await api.post(`${O}/${id}/welcome/draft`, {}) } catch (err) { render(m.body, alertBox('error', 'Could not draft', err.message)); return }
    render(m.body, html`<form class="stack" novalidate data-welcome-form>
      <p class="muted text-xs">${ico(draft.source === 'ai' ? 'sparkles' : 'file-text')} ${draft.source === 'ai' ? 'AI draft' : 'Template draft (AI is off or unavailable)'} - review before sending.</p>
      ${field({ label: 'Subject', name: 'subject', value: draft.subject, required: true, attrs: 'maxlength="200"' })}
      ${field({ label: 'Message', name: 'body', type: 'textarea', value: draft.body, required: true, attrs: 'rows="14"' })}<div data-error></div></form>`)
    $('[data-send]', m.el).addEventListener('click', (e) => withBusy(e.currentTarget, async () => {
      const v = formData($('[data-welcome-form]', m.el))
      if (!v.subject || !v.body) return setFieldErrors($('[data-welcome-form]', m.el), { subject: v.subject ? '' : 'Enter a subject', body: v.body ? '' : 'Write the message' })
      try { const next = await api.post(`${O}/${id}/welcome/send`, { subject: v.subject, body: v.body }); m.close(); refresh(next); toast.success('Welcome email sent') } catch (err) {
        render($('[data-error]', m.el), alertBox('error', 'Not sent', err.message))
      }
    }))
  }

  drawHead()
  const renderers = { documents, verification, employee_record: employeeRecord, it, project, induction, complete }
  if (!renderers[currentTab]) currentTab = 'documents'
  const t = tabs($('[data-tabs]', main), {
    tabs: j.steps.map((s) => ({ id: s.id, label: s.label, icon: s.done ? 'circle-check' : STEP_ICONS[s.id] })),
    active: currentTab,
    onChange: (tabId, panel) => { currentTab = tabId; renderers[tabId](panel) },
  })
}

/** Edit the details that document checks compare against. ID numbers need sensitive-data access. */
async function detailsForm(j, done) {
  const sensitive = can('view_sensitive')
  const lk = await lookups().catch(() => ({ departments: [] }))
  const d = openDrawer({ title: 'Joiner details', description: 'Use the details exactly as printed on the ID documents - the checks compare against them.',
    body: html`<form id="joiner-details" class="stack" novalidate>
      ${field({ label: 'Full name', name: 'full_name', value: j.full_name, required: true })}
      <div class="grid-2">
        ${field({ label: 'Personal email', name: 'email', type: 'email', value: j.email })}${field({ label: 'Phone', name: 'phone', type: 'tel', value: j.phone })}
        ${field({ label: 'Date of birth', name: 'date_of_birth', type: 'date', value: j.date_of_birth })}
        ${field({ label: 'Gender', name: 'gender', type: 'select', value: j.gender ?? '', options: [{ value: '', label: 'Not specified' }, ...['female', 'male', 'other', 'undisclosed'].map((g) => ({ value: g, label: titleCase(g) }))] })}
        ${field({ label: 'Designation', name: 'designation', value: j.designation, required: true })}
        ${field({ label: 'Department', name: 'department_id', type: 'select', value: j.department?.id ?? '', options: [{ value: '', label: 'Choose' }, ...lk.departments.map((x) => ({ value: x.id, label: x.name }))] })}
        ${field({ label: 'Joining date', name: 'joining_date', type: 'date', value: j.joining_date, required: true })}
      </div>
      ${sensitive && !j.employee ? html`<div class="grid-2">
        ${field({ label: 'Aadhaar number', name: 'aadhaar_number', placeholder: j.aadhaar_number ? `Leave blank to keep ${j.aadhaar_number}` : '12 digits', autocomplete: 'off', hint: 'Checked with the Verhoeff checksum. Stored encrypted.' })}
        ${field({ label: 'PAN', name: 'pan_number', placeholder: j.pan_number ? `Leave blank to keep ${j.pan_number}` : 'ABCPE1234F', autocomplete: 'off', hint: 'Stored encrypted.' })}</div>`
        : html`<p class="muted text-xs">${j.employee ? 'ID numbers are now managed on the employee record.' : 'You need sensitive-data access to enter ID numbers.'}</p>`}
      <label class="check-inline"><input type="checkbox" class="checkbox" name="requires_experience_letter" ${j.requires_experience_letter ? 'checked' : ''}> Experience / relieving letter required</label>
      <div data-error></div></form>`,
    footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Save details', { type: 'submit', icon: 'save', attrs: 'form="joiner-details"' })}` })
  const form = $('#joiner-details', d.body)
  form.addEventListener('submit', (e) => {
    e.preventDefault()
    setFieldErrors(form, {})
    const v = formData(form)
    const body = { full_name: v.full_name, email: v.email || null, phone: v.phone || null, date_of_birth: v.date_of_birth || null, gender: v.gender || null,
      designation: v.designation, department_id: numOrNull(v.department_id), joining_date: v.joining_date,
      requires_experience_letter: form.elements.requires_experience_letter.checked }
    if (v.aadhaar_number) body.aadhaar_number = v.aadhaar_number
    if (v.pan_number) body.pan_number = v.pan_number
    withBusy($('button[type=submit]', d.el), async () => {
      try { const next = await api.patch(`${O}/${j.id}`, body); d.close(); toast.success('Details saved', 'Document checks were re-run.'); done(next) } catch (err) {
        setFieldErrors(form, err.fields)
        render($('[data-error]', form), alertBox('error', 'Not saved', err.message))
      }
    })
  })
}
