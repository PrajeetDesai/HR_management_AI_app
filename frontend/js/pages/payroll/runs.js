/** Payroll runs (3.5, 3.8): list, start a month, and the run detail (Draft -> Reviewed -> Locked). */
import { api, download } from '../../api.js'
import { auth } from '../../auth.js'
import { $, formData, html, on, render } from '../../dom.js'
import { formatBytes, formatDateTime } from '../../format.js'
import {
  alertBox, animateCounters, badge, btn, confirmDialog, DataTable, emptyState, field, ico, kpiCard, openModal, setFieldErrors, skeletonRows, stepper, toast, withBusy,
} from '../../ui.js'
import { heading, inr, statusChip } from './common.js'
import { showSlip } from './payslips.js'

export async function payrollRunsPage(main) {
  render(main, html`${heading('Payroll runs', 'One run per month: compute, review, then lock. Locked runs produce payslips and statutory files.', btn('Run payroll', { icon: 'calculator', attrs: 'data-new' }), '#/attendance-payroll/payroll')}<div data-table>${skeletonRows(4)}</div>`)
  const host = $('[data-table]', main)
  $('[data-new]', main).addEventListener('click', () => {
    const prev = new Date(new Date().getFullYear(), new Date().getMonth() - 1, 1)
    const m = openModal({ title: 'Run payroll', size: 'sm', description: 'Pay is computed from salary structures, attendance, leave, approved overtime and approved claims.',
      body: html`<form novalidate data-f>${field({ label: 'Month', name: 'month', type: 'month', required: true, value: `${prev.getFullYear()}-${String(prev.getMonth() + 1).padStart(2, '0')}` })}<div data-error></div></form>`,
      footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Compute', { icon: 'calculator', attrs: 'data-go' })}` })
    $('[data-go]', m.el).addEventListener('click', (e) => withBusy(e.currentTarget, async () => {
      const [year, month] = (formData($('[data-f]', m.el)).month || '').split('-').map(Number)
      if (!year) return setFieldErrors($('[data-f]', m.el), { month: 'Pick a month' })
      try { const r = await api.post('/payroll/runs', { year, month }); m.close(); location.hash = `#/attendance-payroll/payroll/${r.id}` } catch (err) { render($('[data-error]', m.el), alertBox('error', 'Not started', err.message)) }
    }))
  })
  let runs
  try { runs = await api.get('/payroll/runs') } catch (err) { return render(host, alertBox('error', err.message)) }
  if (!host.isConnected) return
  new DataTable(host, { caption: 'Payroll runs', data: runs, pageSize: 12,
    onRowClick: (r) => { location.hash = `#/attendance-payroll/payroll/${r.id}` },
    empty: { icon: 'calculator', title: 'No payroll runs yet', description: 'Start with Run payroll.' },
    columns: [{ key: 'label', header: 'Month', render: (r) => html`<a class="bold" href="#/attendance-payroll/payroll/${r.id}">${r.label}</a>` },
      { key: 'status', header: 'Status', render: (r) => statusChip(r.status) }, { key: 'employees', header: 'Employees' },
      { key: 'gross', header: 'Gross', render: (r) => html`<span class="amount">${inr(r.totals.gross || 0)}</span>` },
      { key: 'net', header: 'Net pay', render: (r) => html`<span class="amount">${inr(r.totals.net_pay || 0)}</span>` }] })
}

const FILES = { pf_ecr: 'PF ECR file (EPFO upload)', esic: 'ESIC monthly contribution (upload)', pt_register: 'Professional Tax register', salary_register: 'Salary register (Excel)', salary_register_pdf: 'Salary register (PDF)' }

export async function payrollRunPage(main, { id }) {
  let run
  try { run = await api.get(`/payroll/runs/${id}`) } catch (err) { return render(main, emptyState({ icon: 'calculator', title: 'Run not found', description: err.message })) }
  render(main, html`<a class="back-link" href="#/attendance-payroll/payroll">${ico('arrow-left')}All runs</a><div data-head></div><div data-slips></div>`)
  const draw = () => {
    const t = run.totals
    const idx = { draft: 0, reviewed: 1, locked: 2 }[run.status]
    render($('[data-head]', main), html`${heading(`Payroll: ${run.label}`, '', html`
      ${run.status === 'draft' ? html`${btn('Recompute', { variant: 'outline', icon: 'refresh-cw', attrs: 'data-act="compute"' })}${btn('Mark reviewed', { icon: 'check', attrs: 'data-act="review"' })}` : ''}
      ${run.status === 'reviewed' ? html`${btn('Back to draft', { variant: 'outline', icon: 'undo-2', attrs: 'data-act="reopen"' })}${btn('Lock payroll', { variant: 'success', icon: 'lock', attrs: 'data-act="lock"' })}` : ''}
      ${run.status === 'locked' ? html`${btn('Email payslips', { variant: 'outline', icon: 'mail', attrs: 'data-act="email"' })}${auth.hasRole('admin') ? btn('Unlock', { variant: 'ghost', icon: 'lock-open', attrs: 'data-unlock' }) : ''}` : ''}`, '#/attendance-payroll/payroll')}
      <div class="page-meta flex wrap items-center gap-3 mb-4">${statusChip(run.status)}<span class="muted text-sm">Computed ${formatDateTime(run.computed_at)}${run.locked_at ? ` · locked ${formatDateTime(run.locked_at)}` : ''}${run.payslips_emailed_at ? ' · payslips emailed' : ''}</span></div>
      <section class="card card-pad mb-6">${stepper([{ title: 'Draft', description: 'Compute and check' }, { title: 'Reviewed', description: 'HR has checked the figures' }, { title: 'Locked', description: 'Payslips and statutory files' }]
        .map((s, i) => ({ ...s, status: i < idx || run.status === 'locked' ? 'complete' : i === idx ? 'current' : 'upcoming' })), { horizontal: true })}</section>
      <div class="grid-4 stagger mb-6">${kpiCard({ label: 'Employees', value: t.employees || 0, icon: 'users' })}${kpiCard({ label: 'Gross pay', value: t.gross || 0, format: 'amount', icon: 'wallet', tone: 'info' })}
        ${kpiCard({ label: 'Net pay', value: t.net_pay || 0, format: 'amount', icon: 'banknote', tone: 'success' })}${kpiCard({ label: 'LOP days', value: t.lop_days || 0, format: 'decimal', icon: 'user-x', tone: 'warning' })}</div>
      ${t.held ? html`<div class="mt-4 mb-4">${alertBox('warning', `${inr(t.held)} of the net pay is held`, 'It belongs to employees who are leaving and is paid through their full and final settlement. Do not pay it with this run.')}</div>` : ''}
      <div class="grid-3 mb-6"><section class="card card-pad"><p class="muted text-sm">PF (employee + employer + EDLI/admin)</p><p class="text-lg bold">${inr((t.pf_employee || 0) + (t.pf_employer || 0) + (t.edli_admin || 0))}</p></section>
        <section class="card card-pad"><p class="muted text-sm">ESIC (employee + employer)</p><p class="text-lg bold">${inr((t.esic_employee || 0) + (t.esic_employer || 0))}</p></section>
        <section class="card card-pad"><p class="muted text-sm">Professional Tax · Reimbursements</p><p class="text-lg bold">${inr(t.pt || 0)} · ${inr(t.reimbursements || 0)}</p></section></div>
      ${run.warnings?.length ? alertBox('warning', 'Left out of statutory files', html`<ul class="reasons">${run.warnings.map((w) => html`<li>${w}</li>`)}</ul>`) : ''}
      ${run.files.length ? html`<section class="card mb-6 mt-4"><div class="card-header"><h2 class="card-title">${ico('landmark')} Statutory files</h2></div><div class="card-body"><ul class="list-divided">
        ${run.files.map((f) => html`<li class="list-row"><span class="flex-1"><span class="bold">${FILES[f.kind] || f.kind}</span><span class="block muted text-xs">${f.name} · ${formatBytes(f.size_bytes)}</span></span>
          ${btn(`Download ${f.name}`, { variant: 'outline', size: 'sm', icon: 'download', iconOnly: true, attrs: html`data-file="${f.id}" data-name="${f.name}"` })}</li>`)}</ul></div></section>` : ''}`)
    animateCounters($('[data-head]', main))
  }
  const slipsTable = () => {
    render($('[data-slips]', main), html`<div data-t></div>`)
    new DataTable($('[data-t]', main), { caption: 'Payslips in this run', pageSize: 20, searchable: 'Name or code…', fetch: (p) => api.get(`/payroll/runs/${id}/payslips`, p),
      onRowClick: (s) => showSlip({ ...s, period: run.label }), empty: { icon: 'wallet', title: 'No payslips', description: 'Nobody matches, or nobody was paid in this month.' },
      columns: [{ key: 'name', header: 'Employee', render: (s) => html`<span class="bold">${s.employee.full_name}</span><p class="muted text-xs">${s.employee.employee_code}</p>` },
        { key: 'paid_days', header: 'Paid days' }, { key: 'gross', header: 'Gross', render: (s) => html`<span class="amount">${inr(s.gross)}</span>` },
        { key: 'pf', header: 'PF', render: (s) => inr(s.deductions.pf) }, { key: 'esic', header: 'ESIC', render: (s) => inr(s.deductions.esic) },
        { key: 'pt', header: 'PT', render: (s) => inr(s.deductions.pt) }, { key: 'net_pay', header: 'Net pay', render: (s) => html`<strong class="amount">${inr(s.net_pay)}</strong>${s.statutory.held_for_fnf ? html` ${badge('Held', 'warning')}` : ''}` }] })
  }
  draw()
  slipsTable()
  const head = $('[data-head]', main)
  const LOCK_MSG = 'Payslip PDFs and the PF, ESIC and PT files are generated. The run can then only be unlocked by an Admin.'
  on(head, 'click', '[data-act]', async (e, b) => {
    const act = b.dataset.act
    if (act === 'lock' && !(await confirmDialog({ title: `Lock ${run.label} payroll?`, description: LOCK_MSG, confirmLabel: 'Lock payroll' }))) return
    withBusy(b, async () => {
      try {
        if (act === 'email') { const r = await api.post(`/payroll/runs/${id}/email`, {}); toast.success(r.detail); return }
        run = await api.post(`/payroll/runs/${id}/${act}`, {})
        toast.success({ compute: 'Payroll recomputed', review: 'Marked as reviewed', reopen: 'Back to draft', lock: 'Payroll locked' }[act])
        draw()
        slipsTable()
      } catch (err) { toast.error('Not done', err.message) }
    })
  })
  on(head, 'click', '[data-file]', (e, b) => download(`/compliance/files/${b.dataset.file}/download`, b.dataset.name).catch((err) => toast.error('Download failed', err.message)))
  on(head, 'click', '[data-unlock]', () => {
    const m = openModal({ title: `Unlock ${run.label}?`, size: 'sm', description: 'Statutory files and payslip PDFs are removed until it is locked again. The reason is kept in the audit log.',
      body: html`<form novalidate data-u>${field({ label: 'Reason', name: 'reason', type: 'textarea', required: true, attrs: 'rows="3"' })}</form>`,
      footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Unlock', { variant: 'danger', icon: 'lock-open', attrs: 'data-go' })}` })
    $('[data-go]', m.el).addEventListener('click', (e) => withBusy(e.currentTarget, async () => {
      const reason = formData($('[data-u]', m.el)).reason
      if (!reason || reason.length < 5) return setFieldErrors($('[data-u]', m.el), { reason: 'Give the reason (at least 5 characters)' })
      try { run = await api.post(`/payroll/runs/${id}/unlock`, { reason }); m.close(); toast.success('Payroll unlocked'); draw() } catch (err) { setFieldErrors($('[data-u]', m.el), { reason: err.message }) }
    }))
  })
}
