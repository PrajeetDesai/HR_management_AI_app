/** Approvals: inbox, my requests, request drawer (approve/reject/withdraw), new request. */
import { api } from '../api.js'
import { auth } from '../auth.js'
import { $, formData, html, on, render } from '../dom.js'
import { formatDateTime, timeAgo, titleCase } from '../format.js'
import { getCounts, refreshCounts } from '../layout.js'
import {
  alertBox, btn, field, ico, openDrawer, openModal, pagedList, pageHeader, setFieldErrors, skeletonRows, statusBadge,
  stepper, tabs, toast, withBusy,
} from '../ui.js'

const STEP_STATUS = { approved: 'complete', pending: 'current', waiting: 'upcoming', rejected: 'rejected', skipped: 'skipped' }

export async function approvalsPage(main, params) {
  render(main, html`${pageHeader('Approvals', "Review requests waiting for you and track the ones you've raised.",
    auth.can('approvals', 'create') ? btn('New request', { icon: 'plus', attrs: 'data-new' }) : '')}<div data-tabs></div>`)

  const lists = {}
  const list = (panel, url, title, description) => pagedList(panel, {
    fetch: (p) => api.get(url, p),
    draw: (items) => html`<ul class="stack-sm stagger">${items.map((r) => html`<li>
      <a class="card card-interactive card-pad flex items-center gap-3 wrap" href="#/approvals/${r.id}">
        <span class="icon-tile tone-primary">${ico('clipboard-list')}</span>
        <span class="flex-1 min-w-0"><span class="block bold truncate"><span class="sr-only">Open request: </span>${r.title}</span>
          <span class="block muted text-xs">${titleCase(r.module)} · #${r.id} · ${timeAgo(r.created_at)} · step ${r.current_step} of ${r.steps.length}</span></span>
        ${statusBadge(r.status)}</a></li>`)}</ul>`,
    empty: { icon: 'inbox', title, description },
  })
  const reloadLists = () => Object.values(lists).forEach((l) => l.load())

  const counts = getCounts()
  tabs($('[data-tabs]', main), {
    tabs: [{ id: 'inbox', label: 'Waiting for me', icon: 'inbox', count: counts.approvals || '' }, { id: 'mine', label: 'My requests', icon: 'send' }],
    onChange: (id, panel) => {
      lists[id] = id === 'inbox'
        ? list(panel, '/approvals/inbox', 'Nothing to approve', 'Requests that need your decision will show up here.')
        : list(panel, '/approvals/mine', 'No requests yet', 'Use “New request” to submit leave, resignations or other requests.')
    },
  })

  $('[data-new]', main)?.addEventListener('click', () => newRequest((req) => { reloadLists(); window.location.hash = `#/approvals/${req.id}` }))
  if (params.id) openRequest(params.id, () => { reloadLists(); refreshCounts() })
}

function openRequest(id, onChanged) {
  const d = openDrawer({ title: 'Approval request', body: skeletonRows(4, 'sk-block'), onClose: () => {
    if (window.location.hash.startsWith(`#/approvals/${id}`)) history.replaceState(null, '', '#/approvals')
  } })
  const draw = (req) => {
    const user = auth.user
    const current = req.steps.find((s) => s.status === 'pending')
    const canAct = req.status === 'pending' && current && req.requested_by_id !== user.id && auth.can('approvals', 'approve') &&
      (current.approver_user_id === user.id || (current.approver_user_id == null && current.approver_role === user.role) || user.role === 'admin')
    const isMine = req.requested_by_id === user.id && req.status === 'pending'
    $('.overlay-title', d.el).textContent = req.title
    render(d.body, html`<div class="stack-lg">
      <div class="flex items-center justify-between">${statusBadge(req.status)}<span class="muted text-xs">Submitted ${formatDateTime(req.created_at)}</span></div>
      ${req.payload && Object.keys(req.payload).length ? html`<dl class="payload">${Object.entries(req.payload).map(([k, v]) => html`<div><dt class="muted text-xs">${titleCase(k)}</dt><dd>${String(v)}</dd></div>`)}</dl>` : ''}
      <div><h3 class="mb-4">Approval chain</h3>${stepper(req.steps.map((s) => ({
        title: s.name, status: STEP_STATUS[s.status],
        description: s.approver_role ? `Any ${titleCase(s.approver_role)} user` : 'Assigned approver',
        note: s.acted_at || s.comments ? html`${s.acted_at ? html`<p class="muted">${titleCase(s.status)} · ${formatDateTime(s.acted_at)}</p>` : ''}${s.comments ? html`<p>“${s.comments}”</p>` : ''}` : '',
      })))}</div>
      ${canAct ? html`<form data-decide novalidate>${field({ label: 'Comment', name: 'comment', type: 'textarea', hint: 'Required when rejecting.', placeholder: 'Add a note for the requester…' })}
        <div class="flex justify-end gap-2 mt-4">${btn('Reject', { variant: 'outline', icon: 'x', attrs: 'data-act="reject"' })}${btn('Approve', { variant: 'success', icon: 'check', attrs: 'data-act="approve"' })}</div></form>` : ''}
      ${isMine && !canAct ? html`<div class="flex justify-end">${btn('Withdraw request', { variant: 'outline', attrs: 'data-act="cancel"' })}</div>` : ''}
    </div>`)
  }
  on(d.body, 'click', '[data-act]', async (e, b) => {
    const action = b.dataset.act
    const form = $('[data-decide]', d.body)
    const comment = form ? formData(form).comment : ''
    if (action === 'reject' && !comment) return setFieldErrors(form, { comment: 'Please add a comment explaining the rejection' })
    await withBusy(b, async () => {
      try {
        const req = await api.post(`/approvals/${id}/${action}`, action === 'cancel' ? undefined : { comment: comment || null })
        toast.success({ approve: 'Approved', reject: 'Rejected', cancel: 'Request withdrawn' }[action])
        draw(req)
        onChanged()
      } catch (err) { toast.error('Action failed', err.message) }
    })
  })
  api.get(`/approvals/${id}`).then(draw).catch((err) => render(d.body, alertBox('error', err.message)))
}

async function newRequest(onCreated) {
  const m = openModal({ title: 'New request', description: 'Route a request through an approval workflow.', body: skeletonRows(3, 'sk-line'),
    footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Submit', { type: 'submit', icon: 'send', attrs: 'form="new-request" data-submit' })}` })
  const workflows = (await api.get('/approvals/workflows')).filter((w) => !['resignation', 'fnf_settlement'].includes(w.code)) // started from Compliance & Exit
  render(m.body, html`<form id="new-request" class="stack" novalidate>
    ${field({ label: 'Request type', name: 'workflow_code', type: 'select', required: true, options: [{ value: '', label: '— Select workflow —' }, ...workflows.map((w) => ({ value: w.code, label: w.name }))] })}
    ${field({ label: 'Title', name: 'title', required: true, placeholder: 'e.g. Casual leave, 12–14 Dec', attrs: 'maxlength="200"' })}
    ${field({ label: 'Details', name: 'details', type: 'textarea', attrs: 'maxlength="2000"' })}</form>`)
  const form = $('#new-request', m.body)
  form.addEventListener('submit', async (e) => {
    e.preventDefault()
    const v = formData(form)
    const errors = {}
    if (!v.workflow_code) errors.workflow_code = 'Choose a request type'
    if (!v.title) errors.title = 'Title is required'
    setFieldErrors(form, errors)
    if (Object.keys(errors).length) return
    await withBusy($('[data-submit]', m.el), async () => {
      try {
        const req = await api.post('/approvals', { workflow_code: v.workflow_code, entity_type: 'manual_request', entity_id: String(Date.now()),
          title: v.title, payload: v.details ? { details: v.details } : null })
        toast.success('Request submitted', 'Approvers have been notified.')
        m.close()
        onCreated(req)
      } catch (err) { setFieldErrors(form, err.fields); toast.error('Could not submit', err.message) }
    })
  })
}
