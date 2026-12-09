/** Settings (appearance, security, users, roles, audit log, employee codes) and DPDP privacy requests. */
import { api, download } from '../api.js'
import { auth } from '../auth.js'
import { theme } from '../theme.js'
import { $, $$, formData, html, on, raw, render } from '../dom.js'
import { formatDateTime, titleCase } from '../format.js'
import { exitPolicy } from './exit/policy.js'
import { analyticsSettings } from './analytics/settings.js'
import { choosePerson } from './people.js'
import {
  alertBox, badge, bindPasswordRules, bindPasswordToggles, btn, DataTable, field, ico, openModal, pageHeader,
  passwordIsStrong, passwordRules, setFieldErrors, skeleton, statusBadge, tabs, toast, withBusy,
} from '../ui.js'

// ---- Appearance -------------------------------------------------------------
function appearance(panel) {
  const options = [['light', 'Light', 'sun'], ['dark', 'Dark', 'moon'], ['system', 'System', 'monitor']]
  render(panel, html`<div class="card"><div class="card-header"><div><h2 class="card-title">Theme</h2>
    <p class="card-desc">Saved to your account, so it follows you across devices.</p></div></div>
    <div class="card-body"><div class="grid-3" role="group" aria-label="Theme">${options.map(([v, l, i]) =>
      html`<button type="button" class="theme-option" aria-pressed="${String(theme.value === v)}" data-theme-option="${v}">
        <div class="theme-preview ${v}" aria-hidden="true"></div><span class="flex items-center gap-2 bold">${ico(i)}${l}</span></button>`)}</div></div></div>`)
  on(panel, 'click', '[data-theme-option]', (e, b) => {
    theme.set(b.dataset.themeOption)
    $$('[data-theme-option]', panel).forEach((x) => x.setAttribute('aria-pressed', String(x === b)))
  })
}

// ---- Security ---------------------------------------------------------------
function security(panel) {
  render(panel, html`<div class="card"><div class="card-header"><div><h2 class="card-title">Change password</h2>
    <p class="card-desc">Changing your password signs you out on all devices.</p></div></div>
    <div class="card-body"><form class="stack" novalidate data-pw>
      ${field({ label: 'Current password', name: 'current_password', type: 'password', required: true, autocomplete: 'current-password' })}
      ${field({ label: 'New password', name: 'new_password', type: 'password', required: true, autocomplete: 'new-password' })}
      ${passwordRules()}
      ${field({ label: 'Confirm new password', name: 'confirm', type: 'password', required: true, autocomplete: 'new-password' })}
      <div>${btn('Update password', { type: 'submit' })}</div></form></div></div>`)
  const form = $('[data-pw]', panel)
  bindPasswordToggles(panel)
  bindPasswordRules($('[name=new_password]', form), $('[data-password-rules]', form))
  form.addEventListener('submit', async (e) => {
    e.preventDefault()
    const v = formData(form)
    const errors = {}
    if (!v.current_password) errors.current_password = 'Enter your current password'
    if (!passwordIsStrong(v.new_password)) errors.new_password = 'Password does not meet all requirements'
    if (v.new_password !== v.confirm) errors.confirm = 'Passwords do not match'
    setFieldErrors(form, errors)
    if (Object.keys(errors).length) return
    await withBusy($('[type=submit]', form), async () => {
      try {
        await api.post('/auth/change-password', { current_password: v.current_password, new_password: v.new_password })
        toast.success('Password changed', 'Please sign in again.')
        await auth.logout()
        window.location.hash = '#/login'
      } catch (err) { setFieldErrors(form, { current_password: err.message, ...err.fields }) }
    })
  })
}

// ---- Users ------------------------------------------------------------------
function users(panel) {
  const isLocked = (u) => u.locked_until && new Date(u.locked_until) > new Date()
  const canEdit = auth.can('users', 'update')
  const table = new DataTable(panel, {
    caption: 'Users',
    toolbar: auth.can('users', 'create') ? btn('Add user', { icon: 'plus', attrs: 'data-add-user' }) : '',
    searchable: 'Name or email…',
    fetch: (p) => api.get('/users', p),
    columns: [
      { key: 'full_name', header: 'Name', render: (u) => html`<p class="bold">${u.full_name}</p><p class="muted text-xs">${u.email}</p>` },
      { key: 'role', header: 'Role', render: (u) => badge(titleCase(u.role), 'secondary') },
      { key: 'is_active', header: 'Status', render: (u) => statusBadge(isLocked(u) ? 'locked' : u.is_active ? 'active' : 'inactive') },
      { key: 'last_login_at', header: 'Last sign-in', render: (u) => formatDateTime(u.last_login_at) },
      { key: 'actions', header: 'Actions', render: (u) => (canEdit ? html`<div class="flex gap-1 justify-end">
          ${isLocked(u) ? btn('Unlock', { variant: 'outline', size: 'sm', icon: 'lock-open', attrs: html`data-unlock="${u.id}"` }) : ''}
          ${u.id !== auth.user.id ? btn(u.is_active ? 'Deactivate' : 'Activate', { variant: 'ghost', size: 'sm', attrs: html`data-toggle="${u.id}" data-active="${u.is_active}"` }) : ''}</div>` : '') },
    ],
  })
  const load = () => table.load()
  on(panel, 'click', '[data-unlock]', async (e, b) => {
    try { await api.post(`/users/${b.dataset.unlock}/unlock`); toast.success('Account unlocked'); load() } catch (err) { toast.error('Unlock failed', err.message) }
  })
  on(panel, 'click', '[data-toggle]', async (e, b) => {
    try { await api.patch(`/users/${b.dataset.toggle}`, { is_active: b.dataset.active !== 'true' }); toast.success('User updated'); load() } catch (err) { toast.error('Update failed', err.message) }
  })
  on(panel, 'click', '[data-add-user]', (e, b) => withBusy(b, async () => {
    const roles = ['employee', 'manager', 'hr', 'admin'].filter((r) => auth.hasRole('admin') || !['admin', 'hr'].includes(r))
    let who = null
    try { who = auth.can('employees') ? await choosePerson({ keep: [{ value: '', label: '— Not linked —' }], pick: false }) : null } catch { /* the login can be created without the link */ }
    const m = openModal({ title: 'Add user', body: html`<form id="user-form" class="stack" novalidate>
        ${field({ label: 'Full name', name: 'full_name', required: true })}
        ${field({ label: 'Email', name: 'email', type: 'email', required: true })}
        ${field({ label: 'Role', name: 'role', type: 'select', options: roles.map((r) => ({ value: r, label: titleCase(r) })) })}
        ${who ? field({ label: 'Employee record', name: 'employee_id', type: 'select', options: who.options, hint: 'Needed for their own profile, leave and payslips.' }) : ''}
        ${field({ label: 'Temporary password', name: 'password', type: 'password', required: true, autocomplete: 'new-password' })}
        ${passwordRules()}</form>`,
      footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Create', { type: 'submit', attrs: 'form="user-form" data-create' })}` })
    const form = $('#user-form', m.el)
    who?.bind($('[name=employee_id]', form))
    bindPasswordToggles(form)
    bindPasswordRules($('[name=password]', form), $('[data-password-rules]', form))
    form.addEventListener('submit', async (e) => {
      e.preventDefault()
      const v = formData(form)
      if (!passwordIsStrong(v.password)) return setFieldErrors(form, { password: 'Password does not meet all requirements' })
      await withBusy($('[data-create]', m.el), async () => {
        try {
          await api.post('/users', { ...v, employee_id: Number(v.employee_id) || null })
          toast.success('User created'); m.close(); load()
        } catch (err) { setFieldErrors(form, Object.keys(err.fields).length ? err.fields : { [/linked/.test(err.message) ? 'employee_id' : 'email']: err.message }) }
      })
    })
  }))
}

// ---- Roles & permissions ----------------------------------------------------
async function roles(panel) {
  render(panel, skeleton('sk-chart'))
  let data
  try { data = await api.get('/roles') } catch (err) { return render(panel, alertBox('error', err.message)) }
  let role = 'hr'
  const draw = () => {
    const locked = role === 'admin'
    const grants = data.matrix[role] || {}
    render(panel, html`<div class="card"><div class="card-header"><div><h2 class="card-title">Roles & permissions</h2>
        <p class="card-desc">Choose what each role can do in every module. Admin always has full access.</p></div>
      <div class="flex gap-2"><label class="sr-only" for="role-pick">Role</label><select class="select" id="role-pick" data-role>${data.roles.map((r) =>
        html`<option value="${r}" ${r === role ? raw('selected') : ''}>${titleCase(r)}</option>`)}</select>
        ${btn('Save', { attrs: `data-save-perms ${locked ? 'disabled' : ''}` })}</div></div>
      <div class="card-body table-scroll">${locked ? html`<div class="mb-4">${alertBox('info', 'Admin permissions are fixed so the system can never be locked out.')}</div>` : ''}
        <table class="matrix"><caption class="sr-only">Permission matrix for ${role}</caption>
          <thead><tr><th scope="col">Module</th>${data.actions.map((a) => html`<th scope="col">${titleCase(a)}</th>`)}</tr></thead>
          <tbody>${data.modules.map((m) => html`<tr><th scope="row">${titleCase(m)}</th>${data.actions.map((a) => html`<td>
            <input type="checkbox" class="checkbox" data-perm="${m}:${a}" aria-label="${titleCase(role)} can ${a} ${titleCase(m)}"
              ${(grants[m] || []).includes(a) ? raw('checked') : ''} ${locked ? raw('disabled') : ''}></td>`)}</tr>`)}</tbody></table></div></div>`)
  }
  draw()
  on(panel, 'change', '[data-role]', (e, s) => { role = s.value; draw() })
  on(panel, 'click', '[data-save-perms]', (e, b) => withBusy(b, async () => {
    const permissions = {}
    for (const cb of $$('[data-perm]:checked', panel)) {
      const [m, a] = cb.dataset.perm.split(':')
      ;(permissions[m] ||= []).push(a)
    }
    try {
      await api.put(`/roles/${role}/permissions`, { permissions })
      data.matrix[role] = permissions
      toast.success(`Permissions for ${titleCase(role)} saved`)
      auth.reloadUser()
    } catch (err) { toast.error('Save failed', err.message) }
  }))
}

// ---- Audit log --------------------------------------------------------------
function auditLog(panel) {
  const f = { entity_type: 'all', action: 'all' }
  const opt = (list, name) => html`<select class="select" data-filter="${name}" aria-label="${titleCase(name)}"><option value="all">All ${name === 'action' ? 'actions' : 'records'}</option>
    ${list.map((v) => html`<option value="${v}">${titleCase(v)}</option>`)}</select>`
  const diff = (r) => {
    const keys = Object.keys({ ...(r.old_values || {}), ...(r.new_values || {}) }).filter((k) => !['created_at', 'updated_at', 'hashed_password'].includes(k))
    if (!keys.length) return '—'
    return html`<details><summary>${keys.length} field${keys.length > 1 ? 's' : ''}</summary><ul class="text-xs mt-2">${keys.slice(0, 12).map((k) => html`<li>
      <span class="bold">${k}:</span> ${r.old_values && k in r.old_values ? html`<span class="diff-old">${String(r.old_values[k])}</span>` : ''}
      ${r.new_values && k in r.new_values ? html`<span class="diff-new">${String(r.new_values[k])}</span>` : ''}</li>`)}</ul></details>`
  }
  const variant = { create: 'success', update: 'info', delete: 'danger' }
  const table = new DataTable(panel, {
    caption: 'Audit log',
    pageSize: 20,
    toolbar: html`${opt(['employees', 'users', 'approval_requests', 'approval_steps', 'employee_documents', 'role_permissions', 'auth'], 'entity_type')}
      ${opt(['create', 'update', 'delete', 'login', 'login_failed', 'logout', 'view_sensitive', 'download', 'export'], 'action')}`,
    fetch: (p) => api.get('/audit', { page: p.page, page_size: p.page_size, ...f }),
    empty: { icon: 'history', title: 'No audit entries' },
    columns: [
      { key: 'timestamp', header: 'When', render: (r) => formatDateTime(r.timestamp) },
      { key: 'user_email', header: 'Who', render: (r) => r.user_email || html`<span class="muted">system</span>` },
      { key: 'action', header: 'Action', render: (r) => badge(r.action, variant[r.action] || 'secondary') },
      { key: 'entity_type', header: 'Record', render: (r) => html`<span class="mono">${r.entity_type}${r.entity_id ? ` #${r.entity_id}` : ''}</span>` },
      { key: 'changes', header: 'Changes', render: diff },
    ],
  })
  on(panel, 'change', '[data-filter]', (e, s) => { f[s.dataset.filter] = s.value; table.load({ resetPage: true }) })
}

// ---- Employee codes (format used by Onboarding) -------------------------------
function previewCode({ prefix, separator, year, digits }) {
  const y = new Date().getFullYear()
  const parts = [String(prefix || '').toUpperCase()]
  if (year === 'YYYY') parts.push(String(y))
  else if (year === 'YY') parts.push(String(y % 100).padStart(2, '0'))
  return parts.join(separator) + separator + '1'.padStart(Number(digits) || 4, '0')
}

async function employeeCodes(panel) {
  render(panel, skeleton('sk-block'))
  let fmt
  try { fmt = await api.get('/settings/employee-code') } catch (err) { return render(panel, alertBox('error', err.message)) }
  const editable = auth.can('settings', 'update')
  render(panel, html`<div class="card"><div class="card-header"><div><h2 class="card-title">Employee code format</h2>
    <p class="card-desc">New employee codes are generated as prefix + year + sequence when onboarding creates the employee record. The sequence restarts each year.</p></div></div>
    <div class="card-body"><form class="stack" novalidate data-code-form>
      <div class="grid-4">
        ${field({ label: 'Prefix', name: 'prefix', value: fmt.prefix, required: true, hint: '1-10 letters or digits', attrs: `maxlength="10" ${editable ? '' : 'disabled'}` })}
        ${field({ label: 'Separator', name: 'separator', type: 'select', value: fmt.separator, options: [{ value: '-', label: 'Dash (-)' }, { value: '/', label: 'Slash (/)' }, { value: '', label: 'None' }], attrs: editable ? '' : 'disabled' })}
        ${field({ label: 'Year', name: 'year', type: 'select', value: fmt.year, options: [{ value: 'YYYY', label: '4 digits (2026)' }, { value: 'YY', label: '2 digits (26)' }, { value: 'none', label: 'No year' }], attrs: editable ? '' : 'disabled' })}
        ${field({ label: 'Sequence digits', name: 'digits', type: 'select', value: fmt.digits, options: [3, 4, 5, 6].map((n) => ({ value: n, label: String(n) })), attrs: editable ? '' : 'disabled' })}
      </div>
      <p>Example: <strong class="mono" data-example>${fmt.example}</strong> · next code to be issued: <strong class="mono" data-next>${fmt.next_code}</strong></p>
      ${editable ? html`<div>${btn('Save format', { type: 'submit', icon: 'save' })}</div>` : html`<p class="muted text-xs">Only administrators can change the format.</p>`}
    </form></div></div>`)
  const form = $('[data-code-form]', panel)
  form.addEventListener('input', () => { $('[data-example]', form).textContent = previewCode(formData(form)) })
  form.addEventListener('submit', (e) => {
    e.preventDefault()
    const v = formData(form)
    if (!/^[A-Za-z0-9]{1,10}$/.test(v.prefix)) return setFieldErrors(form, { prefix: 'Use 1-10 letters or digits' })
    withBusy($('[type=submit]', form), async () => {
      try {
        const saved = await api.put('/settings/employee-code', { prefix: v.prefix, separator: v.separator, year: v.year, digits: Number(v.digits) })
        $('[data-example]', form).textContent = saved.example
        $('[data-next]', form).textContent = saved.next_code
        toast.success('Employee code format saved', `Next code: ${saved.next_code}`)
      } catch (err) { setFieldErrors(form, { prefix: err.message, ...err.fields }) }
    })
  })
}

export function settingsPage(main, params, query = {}) {
  render(main, html`${pageHeader('Settings', 'Personal preferences and system administration.')}<div data-tabs></div>
    <p class="glass-note muted text-xs mt-6 flex items-center gap-1">${ico('shield-check')} All changes are recorded in the audit log.</p>`)
  const items = [
    { id: 'appearance', label: 'Appearance', icon: 'palette', render: appearance },
    { id: 'security', label: 'Security', icon: 'key-round', render: security },
    auth.can('users') && { id: 'users', label: 'Users', icon: 'users', render: users },
    auth.hasRole('admin') && { id: 'roles', label: 'Roles & permissions', icon: 'user-cog', render: roles },
    auth.can('audit') && { id: 'audit', label: 'Audit log', icon: 'history', render: auditLog },
    (auth.can('settings') || auth.can('onboarding', 'create')) && { id: 'employee-codes', label: 'Employee codes', icon: 'id-card', render: employeeCodes },
    auth.can('compliance_exit', 'export') && { id: 'exit-policy', label: 'Exit policy', icon: 'door-open', render: exitPolicy },
    auth.can('analytics', 'update') && { id: 'analytics', label: 'Analytics', icon: 'chart-column', render: analyticsSettings },
  ].filter(Boolean)
  tabs($('[data-tabs]', main), { tabs: items, active: items.some((i) => i.id === query.tab) ? query.tab : undefined, onChange: (id, panel) => items.find((i) => i.id === id).render(panel) })
}

// ---- Privacy (DPDP) requests ------------------------------------------------
export function privacyPage(main) {
  render(main, html`${pageHeader('Privacy requests', 'Data-principal requests under the DPDP Act 2023. Respond within your policy timelines.')}<div data-table></div>`)
  const f = { status: 'pending' }
  const el = $('[data-table]', main)
  const table = new DataTable(el, {
    caption: 'Privacy requests',
    toolbar: html`<select class="select" data-status aria-label="Status">${['pending', 'completed', 'rejected', 'all'].map((s) => html`<option value="${s}">${titleCase(s)}</option>`)}</select>`,
    fetch: (p) => api.get('/privacy/requests', { page: p.page, page_size: p.page_size, ...f }),
    onRowClick: (r) => r.status === 'pending' && resolve(r),
    empty: { icon: 'shield-check', title: 'No requests', description: 'Requests raised by employees will appear here.' },
    columns: [
      { key: 'id', header: '#', render: (r) => `#${r.id}` },
      { key: 'request_type', header: 'Type', render: (r) => badge(titleCase(r.request_type), r.request_type === 'erasure' ? 'danger' : 'info') },
      { key: 'employee_id', header: 'Employee', render: (r) => html`<a href="#/employees/${r.employee_id}">Employee #${r.employee_id}</a>` },
      { key: 'created_at', header: 'Raised', render: (r) => formatDateTime(r.created_at) },
      { key: 'status', header: 'Status', render: (r) => statusBadge(r.status) },
    ],
  })
  $('[data-status]', el).addEventListener('change', (e) => { f.status = e.target.value; table.load({ resetPage: true }) })

  function resolve(r) {
    const erase = r.request_type === 'erasure'
    const m = openModal({ title: `${titleCase(r.request_type)} request #${r.id}`, body: html`<div class="stack">
        ${r.reason ? html`<p><span class="bold">Reason:</span> ${r.reason}</p>` : ''}
        ${erase ? alertBox('warning', 'This cannot be undone', 'Name, contact, ID numbers, bank and salary details and documents will be erased and the login disabled. Statutory fields are retained.') : ''}
        ${r.request_type === 'export' ? btn('Download data export', { variant: 'outline', icon: 'download', attrs: 'data-export' }) : ''}
        ${field({ label: 'Resolution note', name: 'note', type: 'textarea' })}</div>`,
      footer: html`${btn('Reject', { variant: 'outline', attrs: 'data-resolve="reject"' })}${btn(erase ? 'Erase personal data' : 'Mark completed', { variant: erase ? 'danger' : 'primary', attrs: 'data-resolve="complete"' })}` })
    $('[data-export]', m.el)?.addEventListener('click', () => download(`/privacy/employees/${r.employee_id}/export`, `employee-${r.employee_id}-data.json`).catch((err) => toast.error('Export failed', err.message)))
    on(m.el, 'click', '[data-resolve]', (e, b) => withBusy(b, async () => {
      try {
        await api.post(`/privacy/requests/${r.id}/resolve`, { action: b.dataset.resolve, note: $('[name=note]', m.el).value.trim() || null })
        toast.success(b.dataset.resolve === 'complete' ? 'Request completed' : 'Request rejected')
        m.close()
        table.load()
      } catch (err) { toast.error('Action failed', err.message) }
    }))
  }
}
