/** Payslips: employees see and download their own (locked months); HR can look up anyone. */
import { api, download } from '../../api.js'
import { $, html, on, render } from '../../dom.js'
import { alertBox, btn, emptyState, field, openModal, skeletonRows, toast } from '../../ui.js'
import { choosePerson } from '../people.js'
import { heading, inr, isHR } from './common.js'

const LABELS = { basic: 'Basic', hra: 'HRA', special_allowance: 'Special allowance', other_allowances: 'Other allowances', overtime: 'Overtime',
  reimbursements: 'Reimbursements', pf: 'Provident Fund', esic: 'ESIC', pt: 'Professional Tax' }

export async function payslipsPage(main) {
  render(main, html`${heading('Payslips', 'Monthly payslips. A payslip appears once that month\'s payroll is locked.', '', '#/attendance-payroll/payslips')}
    ${isHR() ? html`<div class="toolbar mb-4" data-hr></div>` : ''}<div data-list>${skeletonRows(3)}</div>`)
  let employeeId = null
  const list = $('[data-list]', main)
  const hrBox = $('[data-hr]', main)
  if (hrBox) {
    // Former employees too: their payslips stay available.
    const who = await choosePerson({ load: (search) => api.get('/employees', { page_size: 100, sort: 'name', search }), keep: [{ value: '', label: 'My payslips' }], pick: false })
      .catch(() => ({ options: [{ value: '', label: 'My payslips' }], bind: () => {} }))
    render(hrBox, field({ label: 'Employee', name: 'emp', type: 'select', options: who.options }))
    who.bind($('[name=emp]', hrBox))
    $('[name=emp]', hrBox).addEventListener('change', (e) => { employeeId = e.target.value || null; load() })
  }
  let slips = []
  const load = async () => {
    try { slips = await api.get('/payroll/payslips', employeeId ? { employee_id: employeeId } : {}) } catch (err) { return render(list, alertBox('error', err.message)) }
    render(list, slips.length ? html`<div class="card"><ul class="list-divided">${slips.map((s) => html`<li class="list-row wrap">
        <div class="flex-1 min-w-0"><p class="bold">${s.period}</p><p class="muted text-xs">${s.paid_days} paid days · gross ${inr(s.gross)}</p></div>
        <strong class="amount">${inr(s.net_pay)}</strong>
        ${btn(`View ${s.period}`, { variant: 'ghost', size: 'sm', icon: 'eye', attrs: `data-view="${s.id}"` })}
        ${s.has_pdf ? btn(`Download ${s.period} payslip`, { variant: 'outline', size: 'sm', icon: 'download', iconOnly: true, attrs: `data-pdf="${s.id}"` }) : ''}</li>`)}</ul></div>`
      : html`<div class="card">${emptyState({ icon: 'wallet', title: 'No payslips yet', description: 'Payslips appear here after payroll is locked for a month.' })}</div>`)
  }
  on(list, 'click', '[data-pdf]', (e, b) => {
    const s = slips.find((x) => String(x.id) === b.dataset.pdf)
    download(`/payroll/payslips/${s.id}/pdf`, `Payslip_${s.year}-${String(s.month).padStart(2, '0')}.pdf`).catch((err) => toast.error('Download failed', err.message))
  })
  on(list, 'click', '[data-view]', (e, b) => showSlip(slips.find((x) => String(x.id) === b.dataset.view)))
  load()
}

export function showSlip(s) {
  const rows = (obj) => Object.entries(obj).filter(([, v]) => v).map(([k, v]) => html`<tr><td>${LABELS[k] || k}</td><td class="amount">${inr(v)}</td></tr>`)
  openModal({ title: `Payslip: ${s.period}`, size: 'lg', description: `${s.employee.full_name} · ${s.employee.employee_code}`, body: html`<div class="stack">
    <p class="muted text-sm">${s.days_in_month} days · ${s.paid_days} paid · ${s.lop_days} LOP${s.statutory?.ot_hours ? ` · ${s.statutory.ot_hours} h overtime` : ''}${s.statutory?.pt_state ? ` · PT: ${s.statutory.pt_state}` : ''}</p>
    <div class="grid-2"><table class="slip-table"><caption class="sr-only">Earnings</caption><thead><tr><th scope="col">Earnings</th><th scope="col" class="amount">₹</th></tr></thead><tbody>${rows(s.earnings)}</tbody></table>
      <table class="slip-table"><caption class="sr-only">Deductions</caption><thead><tr><th scope="col">Deductions</th><th scope="col" class="amount">₹</th></tr></thead><tbody>${rows(s.deductions)}</tbody></table></div>
    <p class="text-lg">Net pay <strong>${inr(s.net_pay)}</strong></p>
    <p class="muted text-xs">Employer contributions: EPS ${inr(s.employer.eps || 0)} · EPF ${inr(s.employer.epf_diff || 0)} · EDLI ${inr(s.employer.edli || 0)} · ESIC ${inr(s.employer.esic || 0)}</p>
    ${s.notes.length ? html`<ul class="reasons">${s.notes.map((n) => html`<li>${n}</li>`)}</ul>` : ''}</div>` })
}
