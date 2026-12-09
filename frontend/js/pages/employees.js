/** Employee list, add/edit form, and employee profile (overview, documents, privacy). */
import { api, download, upload } from '../api.js'
import { auth } from '../auth.js'
import { $, create, debounce, formData, html, on, raw, render } from '../dom.js'
import { formatBytes, formatCurrency, formatDate, titleCase, todayISO } from '../format.js'
import { setQuery } from '../router.js'
import {
  descriptionList,
  alertBox, avatar, badge, btn, confirmDialog, DataTable, emptyState, field, fileUpload, ico, openDrawer, pageHeader,
  setFieldErrors, skeleton, skeletonRows, statusBadge, tabs, toast, withBusy,
} from '../ui.js'
import { choosePerson } from './people.js'

const opts = (list = []) => [{ value: '', label: '— Select —' }, ...list.map((x) => ({ value: x.id, label: x.name }))]
let lookupsCache = null
const getLookups = async () => (lookupsCache ||= await api.get('/lookups'))

// ---------------------------------------------------------------------------
// List
// ---------------------------------------------------------------------------
export async function employeesPage(main, params, query) {
  const canCreate = auth.can('employees', 'create')
  render(main, html`${pageHeader('Employees', "Your organisation's employee master records.",
    canCreate ? btn('Add employee', { icon: 'plus', attrs: 'data-add' }) : '')}<div data-table>${skeletonRows(6)}</div>`)
  let table
  $('[data-add]', main)?.addEventListener('click', () => openEmployeeForm(null, (emp) => {
    toast.success('Employee created', `${emp.full_name} (${emp.employee_code})`)
    table?.load()
  }))

  const lookups = await getLookups().catch(() => ({ departments: [] }))
  const filters = { search: query.q || '', status: query.status || 'all', department_id: 'all' }
  const toolbar = html`
    <div class="grow"><div class="input-group">${ico('search')}<input class="input" type="search" data-q value="${filters.search}" placeholder="Search name, code or email" aria-label="Search employees"></div></div>
    <select class="select" data-status aria-label="Filter by status">${[['all', 'All statuses'], ['active', 'Active'], ['notice', 'On notice'], ['exited', 'Exited']].map(([v, l]) =>
      html`<option value="${v}" ${v === filters.status ? raw('selected') : ''}>${l}</option>`)}</select>
    <select class="select" data-dept aria-label="Filter by department"><option value="all">All departments</option>
      ${lookups.departments.map((d) => html`<option value="${d.id}">${d.name}</option>`)}</select>`

  table = new DataTable($('[data-table]', main), {
    caption: 'Employees',
    toolbar,
    pageSize: 20,
    sort: { key: 'employee_code', order: 'asc' },
    fetch: (p) => api.get('/employees', { ...p, ...filters }),
    onRowClick: (e) => { window.location.hash = `#/employees/${e.id}` },
    empty: { icon: 'users', title: 'No matching employees', description: 'Try a different search or filter.' },
    columns: [
      { key: 'name', header: 'Employee', sortable: true, render: (e) => html`<div class="person">${avatar(e.full_name, 'sm', e.photo_url)}
          <div class="min-w-0"><p class="bold truncate">${e.full_name}</p><p class="muted text-xs truncate">${e.email}</p></div></div>` },
      { key: 'employee_code', header: 'Code', sortable: true, render: (e) => html`<span class="mono">${e.employee_code}</span>` },
      { key: 'department', header: 'Department', render: (e) => e.department?.name || '—' },
      { key: 'designation', header: 'Designation', render: (e) => e.designation?.name || '—' },
      { key: 'site', header: 'Site', render: (e) => e.site?.name || '—' },
      { key: 'joining_date', header: 'Joined', sortable: true, render: (e) => formatDate(e.joining_date) },
      { key: 'status', header: 'Status', sortable: true, render: (e) => statusBadge(e.status) },
    ],
  })

  const el = $('[data-table]', main)
  const apply = () => { setQuery({ q: filters.search, status: filters.status }); table.load({ resetPage: true }) }
  $('[data-q]', el).addEventListener('input', debounce((e) => { filters.search = e.target.value.trim(); apply() }, 300))
  $('[data-status]', el).addEventListener('change', (e) => { filters.status = e.target.value; apply() })
  $('[data-dept]', el).addEventListener('change', (e) => { filters.department_id = e.target.value; apply() })
}

// ---------------------------------------------------------------------------
// Create / edit form (in a drawer)
// ---------------------------------------------------------------------------
async function openEmployeeForm(emp, onSaved) {
  const isEdit = Boolean(emp)
  const canSensitive = auth.can('employees', 'view_sensitive')
  const d = openDrawer({ title: isEdit ? 'Edit employee' : 'Add employee', description: isEdit ? emp.full_name : 'Create a new employee master record.',
    body: skeletonRows(6, 'sk-line'), footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn(isEdit ? 'Save changes' : 'Create employee', { type: 'submit', attrs: 'data-save form="employee-form"' })}` })
  const e = emp || {}
  const [L, manager] = await Promise.all([getLookups(), choosePerson({ keep: [{ value: '', label: '— None —' }], current: e.manager, skip: (m) => m.id === e.id })])
  render(d.body, html`<form id="employee-form" class="stack-lg" novalidate>
    <div data-server-error></div>
    <fieldset class="stack"><legend class="bold">Basic details</legend><div class="grid-2">
      ${isEdit ? '' : field({ label: 'Employee code', name: 'employee_code', required: true, placeholder: 'EMP0051' })}
      ${field({ label: 'Status', name: 'status', type: 'select', value: e.status || 'active', options: [{ value: 'active', label: 'Active' }, { value: 'notice', label: 'On notice' }, { value: 'exited', label: 'Exited' }] })}
      ${field({ label: 'First name', name: 'first_name', required: true, value: e.first_name, autocomplete: 'off' })}
      ${field({ label: 'Last name', name: 'last_name', value: e.last_name, autocomplete: 'off' })}
      ${field({ label: 'Work email', name: 'email', type: 'email', required: true, value: e.email })}
      ${field({ label: 'Phone', name: 'phone', type: 'tel', value: e.phone, placeholder: '+91 98765 43210' })}
      ${field({ label: 'Joining date', name: 'joining_date', type: 'date', required: true, value: e.joining_date })}
      ${field({ label: 'Date of birth', name: 'date_of_birth', type: 'date', value: e.date_of_birth, attrs: `max="${todayISO()}"` })}
    </div></fieldset>
    <fieldset class="stack"><legend class="bold">Organisation</legend><div class="grid-2">
      ${field({ label: 'Department', name: 'department_id', type: 'select', value: e.department?.id, options: opts(L.departments) })}
      ${field({ label: 'Designation', name: 'designation_id', type: 'select', value: e.designation?.id, options: opts(L.designations) })}
      ${field({ label: 'Site', name: 'site_id', type: 'select', value: e.site?.id, options: opts(L.sites) })}
      ${field({ label: 'Project', name: 'project_id', type: 'select', value: e.project?.id, options: opts(L.projects) })}
    </div>${field({ label: 'Reporting manager', name: 'manager_id', type: 'select', value: e.manager?.id, options: manager.options })}</fieldset>
    ${canSensitive ? html`<fieldset class="stack"><legend class="bold">Sensitive (encrypted)</legend>
      ${isEdit ? html`<p class="muted text-xs">Leave blank to keep the current value.</p>` : ''}<div class="grid-2">
      ${field({ label: 'Aadhaar', name: 'aadhaar_number', attrs: 'inputmode="numeric"', autocomplete: 'off' })}
      ${field({ label: 'PAN', name: 'pan_number', autocomplete: 'off' })}
      ${field({ label: 'Bank account', name: 'bank_account_number', attrs: 'inputmode="numeric"', autocomplete: 'off' })}
      ${field({ label: 'IFSC', name: 'bank_ifsc', autocomplete: 'off' })}
      ${field({ label: 'Bank name', name: 'bank_name', value: e.bank_name })}
      ${field({ label: 'Annual CTC (₹)', name: 'ctc_annual', type: 'number', attrs: 'min="0"' })}
    </div></fieldset>` : ''}
  </form>`)

  const form = $('#employee-form', d.body)
  manager.bind($('[name=manager_id]', form))
  form.addEventListener('submit', async (evt) => {
    evt.preventDefault()
    const v = formData(form)
    const errors = {}
    if (!isEdit && !v.employee_code) errors.employee_code = 'Employee code is required'
    if (!v.first_name) errors.first_name = 'First name is required'
    if (!/^\S+@\S+\.\S+$/.test(v.email)) errors.email = 'Enter a valid email'
    if (!v.joining_date) errors.joining_date = 'Joining date is required'
    if (v.phone && !/^\+?[0-9 -]{7,20}$/.test(v.phone)) errors.phone = 'Enter a valid phone number'
    if (v.aadhaar_number && !/^[2-9]\d{11}$/.test(v.aadhaar_number.replace(/\s/g, ''))) errors.aadhaar_number = '12 digits, not starting with 0 or 1'
    if (v.pan_number && !/^[A-Z]{5}[0-9]{4}[A-Z]$/i.test(v.pan_number)) errors.pan_number = 'Format: ABCDE1234F'
    if (v.bank_ifsc && !/^[A-Z]{4}0[A-Z0-9]{6}$/i.test(v.bank_ifsc)) errors.bank_ifsc = 'Format: HDFC0001234'
    setFieldErrors(form, errors)
    if (Object.keys(errors).length) return

    const payload = {}
    for (const [k, val] of Object.entries(v)) {
      if (k === 'ctc_annual') continue
      if (['aadhaar_number', 'pan_number', 'bank_account_number', 'bank_ifsc'].includes(k) && !val) continue
      payload[k] = k.endsWith('_id') ? (val ? Number(val) : null) : val === '' ? null : val
    }
    if (canSensitive && v.ctc_annual) payload.salary_structure = { ctc_annual: Number(v.ctc_annual) }
    await withBusy($('[data-save]', d.el), async () => {
      try {
        const saved = isEdit ? await api.patch(`/employees/${emp.id}`, payload) : await api.post('/employees', payload)
        d.close()
        onSaved(saved)
      } catch (err) {
        setFieldErrors(form, err.fields)
        render($('[data-server-error]', form), alertBox('error', err.message))
      }
    })
  })
}

// ---------------------------------------------------------------------------
// Profile
// ---------------------------------------------------------------------------
const dl = descriptionList

export async function employeeDetailPage(main, { id }) {
  render(main, html`<a class="back-link" href="#/employees">${ico('arrow-left')} Employees</a>
    <div class="card card-pad mb-6 profile-card" data-head><div class="flex items-center gap-4">${skeleton('avatar avatar-xl')}<div class="flex-1 stack-sm">${skeleton('sk-title')}${skeleton('sk-line sk-w-50')}</div></div></div>
    <div data-tabs></div>`)
  let emp
  try { emp = await api.get(`/employees/${id}`) } catch (err) {
    return render(main, emptyState({ icon: 'user', title: 'Employee not found', description: err.message, action: html`<a class="btn btn-outline" href="#/employees">${ico('arrow-left')}Back</a>` }))
  }
  let revealed = false

  // Everyone may change their own photo; HR (anyone who can update employees) may change anyone's.
  const mayPhoto = () => !emp.anonymized && (auth.user?.employee_id === emp.id || auth.can('employees', 'update'))
  const drawHead = () => {
    const pick = emp.photo_url ? 'Change photo' : 'Upload photo'
    render($('[data-head]', main), html`<div class="profile-head">
    <div class="profile-photo">${avatar(emp.full_name, 'xl', emp.photo_url)}${mayPhoto()
      ? html`<button type="button" class="profile-photo-edit" data-photo-pick tabindex="-1" aria-hidden="true" title="${pick}">${ico('camera')}</button>` : ''}</div>
    <div class="flex-1 min-w-0"><div class="flex items-center gap-2 wrap"><h1>${emp.full_name}</h1>${statusBadge(emp.status)}${emp.anonymized ? badge('Erased', 'secondary', { icon: 'shield-check' }) : ''}</div>
      <p class="muted">${emp.designation?.name || 'No designation'} · ${emp.department?.name || 'No department'} · <span class="mono">${emp.employee_code}</span></p>
      ${mayPhoto() ? html`<div class="photo-actions">${btn(pick, { variant: 'ghost', size: 'sm', icon: 'camera', attrs: 'data-photo-pick data-photo-btn' })}${emp.photo_url
        ? btn('Remove photo', { variant: 'ghost', size: 'sm', icon: 'trash-2', attrs: 'data-photo-remove' }) : ''}
        <input type="file" accept="image/jpeg,image/png,image/webp" hidden aria-label="Photo file" data-photo-file></div>` : ''}</div>
    ${auth.can('employees', 'update') ? btn('Edit', { variant: 'outline', icon: 'pencil', attrs: 'data-edit' }) : ''}</div>`)
  }
  drawHead()
  const head = $('[data-head]', main)
  const setPhoto = (url, focusSel) => {
    emp.photo_url = url
    if (auth.user && auth.user.employee_id === emp.id) { // your own photo: the top bar shows it too
      auth.user.photo_url = url
      $('.user-btn .avatar')?.replaceWith(create(avatar(auth.user.full_name, 'sm', url)))
    }
    drawHead()
    $(focusSel, head)?.focus()
  }
  on(head, 'click', '[data-photo-pick]', () => $('[data-photo-file]', head)?.click())
  on(head, 'change', '[data-photo-file]', (e, input) => {
    const file = input.files?.[0]
    input.value = '' // choosing the same file again still counts as a change
    if (!file) return
    if (!/\.(jpe?g|png|webp)$/i.test(file.name)) return toast.error('Choose a JPG, PNG or WebP picture')
    if (file.size > 5 * 1024 * 1024) return toast.error('This picture is larger than 5 MB', 'Choose a smaller picture.')
    const fd = new FormData()
    fd.append('file', file)
    return withBusy($('[data-photo-btn]', head), async () => {
      try {
        setPhoto((await api.form(`/employees/${emp.id}/photo`, fd)).photo_url, '[data-photo-btn]')
        toast.success('Photo updated')
      } catch (err) { toast.error('Cannot upload the photo', err.message) }
    })
  })
  on(head, 'click', '[data-photo-remove]', async (e, b) => {
    const ok = await confirmDialog({ title: 'Remove photo?', description: `${emp.full_name}'s photo will be deleted. A drawn picture is shown instead.`, confirmLabel: 'Remove photo', danger: true })
    if (!ok) return
    await withBusy(b, async () => {
      try {
        await api.delete(`/employees/${emp.id}/photo`)
        setPhoto(null, '[data-photo-btn]')
        toast.success('Photo removed')
      } catch (err) { toast.error('Cannot remove the photo', err.message) }
    })
  })
  on($('[data-head]', main), 'click', '[data-edit]', () => openEmployeeForm(emp, (saved) => {
    emp = saved
    revealed = false
    drawHead()
    t.select('overview')
    toast.success('Changes saved')
  }))

  const overview = (panel) => {
    const s = emp.salary_structure
    render(panel, html`<div class="grid-2">
      <div class="card"><div class="card-header"><h2 class="card-title">Personal & contact</h2></div><div class="card-body">
        ${dl([['Email', emp.email], ['Phone', emp.phone], ['Date of birth', formatDate(emp.date_of_birth)], ['Gender', emp.gender && titleCase(emp.gender)]])}</div></div>
      <div class="card"><div class="card-header"><h2 class="card-title">Employment</h2></div><div class="card-body">
        ${dl([['Department', emp.department?.name], ['Designation', emp.designation?.name], ['Site', emp.site?.name], ['Project', emp.project?.name],
          ['Reporting manager', emp.manager ? html`<a href="#/employees/${emp.manager.id}">${emp.manager.full_name}</a>` : null],
          ['Joining date', formatDate(emp.joining_date)], ...(emp.exit_date ? [['Exit date', formatDate(emp.exit_date)]] : [])])}</div></div>
      <div class="card span-2"><div class="card-header"><div><h2 class="card-title">${ico('lock')} Sensitive information</h2>
          <p class="card-desc">Encrypted at rest. Every reveal is recorded in the audit log.</p></div>
        ${auth.can('employees', 'view_sensitive') ? btn(revealed ? 'Hide' : 'Reveal', { variant: 'outline', size: 'sm', icon: revealed ? 'eye-off' : 'eye', attrs: 'data-reveal' }) : ''}</div>
        <div class="card-body">${dl([['Aadhaar', emp.aadhaar_number && html`<span class="mono">${emp.aadhaar_number}</span>`], ['PAN', emp.pan_number && html`<span class="mono">${emp.pan_number}</span>`],
          ['Bank', emp.bank_name], ['Account number', emp.bank_account_number && html`<span class="mono">${emp.bank_account_number}</span>`],
          ['IFSC', emp.bank_ifsc && html`<span class="mono">${emp.bank_ifsc}</span>`], ['Annual CTC', s?.masked ? '₹ ••••••' : s ? formatCurrency(s.ctc_annual) : null]], 'cols-3')}</div></div>
    </div>`)
    $('[data-reveal]', panel)?.addEventListener('click', (e) => withBusy(e.currentTarget, async () => {
      try {
        emp = await api.get(`/employees/${id}`, revealed ? undefined : { reveal: true })
        revealed = !revealed
        overview(panel)
      } catch (err) { toast.error('Cannot reveal', err.message) }
    }))
  }

  const documents = async (panel) => {
    render(panel, html`<div class="grid-3">
      ${auth.can('documents', 'create') ? html`<div class="card"><div class="card-header"><h2 class="card-title">Upload</h2></div><div class="card-body stack-sm">
        <label class="sr-only" for="doc-category">Document category</label><select class="select" id="doc-category" data-category></select><div data-upload></div></div></div>` : ''}
      <div class="card span-2"><div class="card-header"><h2 class="card-title">Documents</h2></div><div class="card-body" data-docs>${skeletonRows(3)}</div></div></div>`)
    const meta = await api.get('/documents/categories')
    const cat = $('[data-category]', panel)
    if (cat) {
      render(cat, html`${meta.categories.map((c) => html`<option value="${c}" ${c === 'other' ? raw('selected') : ''}>${titleCase(c)}</option>`)}`)
      fileUpload($('[data-upload]', panel), {
        accept: meta.allowed_extensions, maxSizeMB: meta.max_size_mb,
        onUpload: async (file, progress) => {
          const fd = new FormData()
          fd.append('file', file)
          fd.append('category', cat.value)
          await upload(`/employees/${id}/documents`, fd, progress)
          toast.success('Document uploaded', file.name)
          loadDocs()
        },
      })
    }
    const box = $('[data-docs]', panel)
    const loadDocs = async () => {
      try {
        const docs = await api.get(`/employees/${id}/documents`)
        render(box, docs.length ? html`<ul class="card list-divided stagger">${docs.map((d) => html`<li class="list-row">
            <span class="icon-tile tone-primary">${ico('file-text')}</span>
            <div class="flex-1 min-w-0"><p class="bold truncate">${d.original_filename}</p><p class="muted text-xs">${titleCase(d.category)} · ${formatBytes(d.size_bytes)} · ${formatDate(d.created_at)}</p></div>
            ${btn(`Download ${d.original_filename}`, { variant: 'ghost', size: 'sm', icon: 'download', iconOnly: true, attrs: html`data-download="${d.id}" data-name="${d.original_filename}"` })}
            ${auth.can('documents', 'delete') ? btn(`Delete ${d.original_filename}`, { variant: 'ghost', size: 'sm', icon: 'trash-2', iconOnly: true, attrs: html`data-delete="${d.id}" data-name="${d.original_filename}"` }) : ''}
          </li>`)}</ul>`
          : emptyState({ icon: 'folder-open', title: 'No documents yet', description: 'Uploaded ID proofs, letters and payslips will appear here.', compact: true }))
      } catch (err) { render(box, alertBox('error', err.message)) }
    }
    on(box, 'click', '[data-download]', (e, b) => download(`/documents/${b.dataset.download}/download`, b.dataset.name).catch((err) => toast.error('Download failed', err.message)))
    on(box, 'click', '[data-delete]', async (e, b) => {
      if (!(await confirmDialog({ title: 'Delete document?', description: `"${b.dataset.name}" will be permanently deleted.`, confirmLabel: 'Delete', danger: true }))) return
      try { await api.delete(`/documents/${b.dataset.delete}`); toast.success('Document deleted'); loadDocs() } catch (err) { toast.error('Could not delete', err.message) }
    })
    loadDocs()
  }

  const privacy = async (panel) => {
    const isSelf = auth.user.employee_id === emp.id
    const canEdit = isSelf || auth.can('privacy', 'approve')
    render(panel, html`<div class="grid-3">
      <div class="card span-2"><div class="card-header"><div><h2 class="card-title">Consent</h2><p class="card-desc">Purposes for which personal data is processed (DPDP Act 2023).</p></div></div>
        <div class="card-body" data-consents>${skeletonRows(4, 'sk-line')}</div></div>
      <div class="card"><div class="card-header"><h2 class="card-title">Data rights</h2></div><div class="card-body stack-sm">
        ${isSelf || auth.can('privacy', 'export') ? btn('Download data (JSON)', { variant: 'outline', icon: 'download', block: true, attrs: 'data-export' }) : ''}
        ${isSelf || auth.can('privacy', 'approve') ? btn('Request erasure', { variant: 'outline', icon: 'trash-2', block: true, attrs: 'data-erase' }) : ''}
        <p class="muted text-xs">Some records (employee code, dates, statutory payroll data) are retained as required by law.</p></div></div></div>`)
    const box = $('[data-consents]', panel)
    const drawConsents = (list) => render(box, html`<ul class="list-divided">${list.map((c) => html`<li class="flex items-center justify-between gap-4 list-row">
        <div><label class="bold" for="consent-${c.purpose}">${c.description}</label>
          <p class="muted text-xs">${c.granted == null ? 'Not recorded' : `${c.granted ? 'Granted' : 'Withdrawn'} on ${formatDate(c.recorded_at)} · notice v${c.notice_version}`}</p></div>
        <input type="checkbox" role="switch" class="switch" id="consent-${c.purpose}" data-purpose="${c.purpose}" ${c.granted ? raw('checked') : ''} ${canEdit ? '' : raw('disabled')}></li>`)}</ul>`)
    on(box, 'change', '[data-purpose]', async (e, input) => {
      try {
        drawConsents(await api.post(`/privacy/consents/${emp.id}`, { purpose: input.dataset.purpose, granted: input.checked }))
        toast.success(input.checked ? 'Consent granted' : 'Consent withdrawn')
      } catch (err) { input.checked = !input.checked; toast.error('Could not update consent', err.message) }
    })
    $('[data-export]', panel)?.addEventListener('click', () =>
      download(isSelf ? '/privacy/me/export' : `/privacy/employees/${emp.id}/export`, `employee-${emp.employee_code}-data.json`).catch((err) => toast.error('Export failed', err.message)))
    $('[data-erase]', panel)?.addEventListener('click', async () => {
      if (!(await confirmDialog({ title: 'Request erasure?', description: 'HR will review the request. Personal data will be anonymised once approved.', confirmLabel: 'Submit request', danger: true }))) return
      try { await api.post('/privacy/requests', { employee_id: emp.id, request_type: 'erasure' }); toast.success('Erasure request submitted', 'HR will review it.') } catch (err) { toast.error('Request failed', err.message) }
    })
    try { drawConsents(await api.get(`/privacy/consents/${emp.id}`)) } catch (err) { render(box, alertBox('error', err.message)) }
  }

  const own = auth.user.employee_id === emp.id
  const t = tabs($('[data-tabs]', main), {
    tabs: [{ id: 'overview', label: 'Overview', icon: 'user' },
      auth.can('documents') && (own || auth.can('employees', 'view_sensitive')) && { id: 'documents', label: 'Documents', icon: 'file-text' },
      auth.can('privacy') && (own || auth.can('privacy', 'approve')) && { id: 'privacy', label: 'Privacy', icon: 'shield-check' }].filter(Boolean),
    onChange: (tabId, panel) => ({ overview, documents, privacy })[tabId](panel),
  })
}
