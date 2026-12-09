/**
 * Candidate profile: details, applications with stage moves and history,
 * interviews and feedback, offers (approval -> PDF -> send -> response),
 * documents and the email log.
 */
import { api, download, upload } from '../../api.js'
import { auth } from '../../auth.js'
import { $, formData, html, on, render } from '../../dom.js'
import { formatBytes, formatDate, formatDateTime, titleCase } from '../../format.js'
import {
  alertBox, avatar, badge, btn, chips, confirmDialog, descriptionList, emptyState, field, fileUpload, ico, openModal, scoreMeter,
  setFieldErrors, skeletonRows, stepper, tabs, timeline, toast, withBusy,
} from '../../ui.js'
import {
  R, SOURCES, STAGES, can, firstName, heading, money, offerStatusBadge, openJobs, stageBadge, stageLabel, years,
} from './common.js'
import { candidateForm } from './candidates.js'
import { emailComposer, interviewList, moveApplication, offerForm, offerResponse, scheduleInterview } from './dialogs.js'

const FLOW = STAGES.filter((s) => s.id !== 'rejected')

/** Stepper for Applied -> ... -> Joined; a rejection is shown at the stage it happened. */
function stageSteps(app) {
  let at = app.stage
  let rejected = false
  if (app.stage === 'rejected') {
    rejected = true
    const last = [...app.history].reverse().find((h) => h.to_stage === 'rejected')
    at = last?.from_stage || 'applied'
  }
  const idx = FLOW.findIndex((s) => s.id === at)
  return FLOW.map((s, i) => ({
    title: s.label,
    status: i < idx || (app.stage === 'joined' && i === idx) ? 'complete' : i === idx ? (rejected ? 'rejected' : 'current') : 'upcoming',
  }))
}

const historyItems = (app) => [...app.history].reverse().map((h) => ({
  title: h.from_stage && h.from_stage !== h.to_stage ? `${stageLabel(h.from_stage)} → ${stageLabel(h.to_stage)}` : h.from_stage ? (h.note || 'Updated') : `Added to ${stageLabel(h.to_stage)}`,
  meta: `${h.changed_by?.full_name || 'System'} · ${formatDateTime(h.changed_at)}`,
  text: h.from_stage && h.from_stage !== h.to_stage ? h.note : null,
  icon: h.to_stage === 'rejected' ? 'user-x' : h.to_stage === 'joined' ? 'user-check' : 'arrow-right',
  tone: h.to_stage === 'rejected' ? 'danger' : h.to_stage === 'joined' ? 'success' : 'primary',
}))

export async function candidateProfilePage(main, { id }, query = {}) {
  let cand
  try { cand = await api.get(`${R}/candidates/${id}`) } catch (err) {
    render(main, emptyState({ icon: 'user', title: 'Candidate not found', description: err.message,
      action: html`<a class="btn btn-outline" href="#/recruitment/candidates">${ico('arrow-left')}Back to candidates</a>` }))
    return
  }
  render(main, html`<a class="back-link" href="#/recruitment/candidates">${ico('arrow-left')}All candidates</a><div data-head></div><div data-tabs></div>`)
  let apps = []
  const loadApps = async () => { apps = await api.get(`${R}/candidates/${id}/applications`); return apps }
  let currentTab = query.tab || 'applications'

  const drawHead = () => render($('[data-head]', main), html`
    ${heading(cand.full_name, '', html`
      ${can('update') ? btn('Edit', { variant: 'outline', icon: 'pencil', attrs: 'data-edit' }) : ''}
      ${can('update') ? btn('Add to job', { variant: 'outline', icon: 'briefcase', attrs: 'data-add-job' }) : ''}
      ${can('delete') ? btn('Delete candidate', { variant: 'ghost', icon: 'trash-2', attrs: 'data-delete' }) : ''}`, '#/recruitment/candidates')}
    <div class="card card-pad mb-6"><div class="profile-head">${avatar(cand.full_name, 'lg')}
      <div class="flex-1 min-w-0"><p class="text-lg bold">${[cand.current_title, cand.current_company].filter(Boolean).join(' at ') || 'Title not stated'}</p>
        <p class="muted">${years(cand.total_experience)} experience · ${cand.location || 'Location not stated'}${cand.notice_period_days != null ? ` · ${cand.notice_period_days} days notice` : ''}</p>
        <div class="flex wrap gap-2 mt-2">${badge(SOURCES[cand.source] || cand.source, 'outline')}${cand.vendor ? badge(`Vendor: ${cand.vendor.name}`, 'info') : ''}
          ${cand.consent_at ? badge('Consent recorded', 'success', { icon: 'shield-check' }) : badge('No consent recorded', 'warning')}
          ${cand.masked ? badge('Contact details hidden', 'secondary', { icon: 'lock' }) : ''}</div></div></div></div>`)
  drawHead()
  const head = $('[data-head]', main)
  on(head, 'click', '[data-edit]', () => candidateForm(cand, (saved) => { cand = saved; drawHead(); t.select(currentTab) }))
  on(head, 'click', '[data-delete]', async () => {
    if (!(await confirmDialog({ title: `Delete ${cand.full_name}?`, description: 'The candidate, their applications, interviews, offers and files are permanently erased (DPDP erasure). This cannot be undone.', confirmLabel: 'Delete permanently', danger: true }))) return
    try { await api.delete(`${R}/candidates/${id}`); toast.success('Candidate deleted'); location.hash = '#/recruitment/candidates' } catch (err) { toast.error('Could not delete', err.message) }
  })
  on(head, 'click', '[data-add-job]', async () => {
    const jobs = (await openJobs().catch(() => [])).filter((j) => !apps.some((a) => a.job.id === j.id))
    const m = openModal({ title: `Add ${cand.full_name} to a job`, size: 'sm',
      body: jobs.length ? html`<form class="stack" novalidate data-addjob>${field({ label: 'Open job', name: 'job_id', type: 'select', required: true, options: [{ value: '', label: 'Choose a job' }, ...jobs.map((j) => ({ value: j.id, label: `${j.title} (${j.code})` }))] })}</form>`
        : html`<p class="muted">There are no other open jobs.</p>`,
      footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${jobs.length ? btn('Add to job', { icon: 'user-plus', attrs: 'data-go' }) : ''}` })
    $('[data-go]', m.el)?.addEventListener('click', (e) => withBusy(e.currentTarget, async () => {
      const form = $('[data-addjob]', m.el)
      const jobId = formData(form).job_id
      if (!jobId) return setFieldErrors(form, { job_id: 'Choose a job' })
      try { await api.post(`${R}/jobs/${jobId}/applications`, { candidate_ids: [cand.id] }); m.close(); toast.success('Added to the job', 'Scored and placed in Applied.'); t.select('applications') } catch (err) { toast.error('Could not add', err.message) }
    }))
  })

  // ---- Overview ------------------------------------------------------------------------
  const overview = async (panel) => {
    render(panel, html`<div class="split">
      <section class="card"><div class="card-header"><h2 class="card-title">Profile</h2></div><div class="card-body">${descriptionList([
        ['Email', cand.email], ['Phone', cand.phone], ['Location', cand.location], ['Experience', years(cand.total_experience)],
        ['Current company', cand.current_company], ['Notice period', cand.notice_period_days != null ? `${cand.notice_period_days} days` : null],
        ['Current CTC', cand.masked ? '₹ ••••••' : cand.current_salary != null ? money(cand.current_salary) : null],
        ['Expected CTC', cand.masked ? '₹ ••••••' : cand.expected_salary != null ? money(cand.expected_salary) : null],
        ['Source', `${SOURCES[cand.source] || cand.source}${cand.source_detail ? ` · ${cand.source_detail}` : ''}`],
        ['Consent', cand.consent_at ? `Recorded ${formatDate(cand.consent_at)}` : 'Not recorded'],
        ['Added', formatDate(cand.created_at)], ['Updated', formatDate(cand.updated_at)]])}</div></section>
      <div class="stack">
        <section class="card"><div class="card-header"><h2 class="card-title">Skills</h2>
          ${can('update') ? btn('Re-scan skills', { variant: 'ghost', size: 'sm', icon: 'refresh-cw', attrs: 'data-rescan' }) : ''}</div>
          <div class="card-body">${cand.skills.length ? chips(cand.skills) : html`<p class="muted text-sm">No skills recorded.</p>`}</div></section>
        <section class="card"><div class="card-header"><h2 class="card-title">Education</h2></div>
          <div class="card-body">${cand.education.length ? html`<ul class="stack-sm">${cand.education.map((e) => html`<li class="flex items-center gap-2">${ico('graduation-cap')}${e}</li>`)}</ul>` : html`<p class="muted text-sm">Not recorded.</p>`}</div></section>
      </div></div>`)
    $('[data-rescan]', panel)?.addEventListener('click', (e) => withBusy(e.currentTarget, async () => {
      try { cand = await api.post(`${R}/candidates/${id}/reparse`, {}); toast.success('Skills re-scanned', 'Using the current skills list.'); overview(panel) } catch (err) { toast.error('Could not re-scan', err.message) }
    }))
  }

  // ---- Applications: stage, score, actions, history -------------------------------------------
  const applications = async (panel) => {
    render(panel, skeletonRows(3))
    try { await loadApps() } catch (err) { render(panel, alertBox('error', 'Applications unavailable', err.message)); return }
    if (!apps.length) {
      render(panel, emptyState({ icon: 'briefcase', title: 'Not in any job yet', description: 'Use "Add to job" to put this candidate in a job\'s pipeline.', compact: true }))
      return
    }
    render(panel, html`<div class="stack">${apps.map((a) => {
      const active = !['joined', 'rejected'].includes(a.stage)
      const targets = STAGES.filter((s) => s.id !== a.stage && s.id !== 'rejected' && (s.id !== 'joined' || a.has_accepted_offer))
      return html`<article class="card app-card" data-app="${a.id}">
        <div class="offer-head"><div class="min-w-0"><a class="bold text-lg" href="#/recruitment/jobs/${a.job.id}">${a.job.title}</a>
          <p class="muted text-xs"><span class="mono">${a.job.code}</span> · added ${formatDate(a.created_at)} · in ${stageLabel(a.stage)} since ${formatDate(a.stage_changed_at)}</p></div>
          <div class="flex items-center gap-3">${stageBadge(a.stage)}${scoreMeter(a.score)}</div></div>
        <div class="mt-4">${stepper(stageSteps(a), { horizontal: true })}</div>
        ${a.rejection_reason ? html`<p class="text-sm mt-2"><span class="text-danger bold">Rejection reason:</span> ${a.rejection_reason}</p>` : ''}
        ${a.score_details?.reasons?.length ? html`<details class="mt-4"><summary>Why this score</summary><ul class="reasons mt-2">${a.score_details.reasons.map((r) => html`<li>${r}</li>`)}</ul></details>` : ''}
        ${can('update') ? html`<div class="toolbar mt-4">
          ${a.stage === 'applied' ? btn('Shortlist', { size: 'sm', icon: 'thumbs-up', attrs: html`data-move="screened" data-id="${a.id}"` }) : ''}
          ${['screened', 'interview'].includes(a.stage) && can('create') ? btn('Schedule interview', { size: 'sm', variant: 'outline', icon: 'calendar-plus', attrs: html`data-schedule="${a.id}"` }) : ''}
          ${['screened', 'interview', 'offer'].includes(a.stage) ? btn('Make offer', { size: 'sm', variant: 'outline', icon: 'handshake', attrs: html`data-offer="${a.id}"` }) : ''}
          ${a.stage === 'offer' && a.has_accepted_offer ? btn('Mark as joined', { size: 'sm', variant: 'success', icon: 'user-check', attrs: html`data-move="joined" data-id="${a.id}"` }) : ''}
          ${btn('Send email', { size: 'sm', variant: 'outline', icon: 'mail', attrs: html`data-email="${a.id}"` })}
          ${a.stage !== 'joined' ? html`<span class="flex items-center gap-1"><label class="sr-only" for="move-${a.id}">Move ${cand.full_name} to stage</label>
            <select class="select btn-sm" id="move-${a.id}" data-target="${a.id}">${targets.map((s) => html`<option value="${s.id}">${s.label}</option>`)}</select>
            ${btn('Move', { size: 'sm', variant: 'outline', icon: 'arrow-right', attrs: html`data-move-select="${a.id}"` })}</span>` : ''}
          ${active ? btn('Reject', { size: 'sm', variant: 'ghost', icon: 'user-x', attrs: html`data-move="rejected" data-id="${a.id}"` }) : ''}
          ${a.stage === 'rejected' ? btn('Reopen', { size: 'sm', variant: 'outline', icon: 'undo-2', attrs: html`data-move="applied" data-id="${a.id}"` }) : ''}
        </div>` : ''}
        <details class="mt-4"><summary>Stage history (${a.history.length})</summary><div class="mt-4">${timeline(historyItems(a))}</div></details>
      </article>`
    })}</div>`)
  }
  const appById = (appId) => apps.find((a) => String(a.id) === String(appId))
  const refreshTab = () => t.select(currentTab)
  const tabsEl = () => $('[data-tabs]', main)

  // ---- Offers: draft -> approval -> PDF -> send -> response -> joined ------------------------------
  const offers = async (panel) => {
    render(panel, skeletonRows(3))
    let groups
    try {
      await loadApps()
      groups = await Promise.all(apps.map(async (a) => ({ app: a, offers: await api.get(`${R}/applications/${a.id}/offers`) })))
    } catch (err) { render(panel, alertBox('error', 'Offers unavailable', err.message)); return }
    const withOffers = groups.filter((g) => g.offers.length || ['screened', 'interview', 'offer'].includes(g.app.stage))
    if (!withOffers.length) {
      render(panel, emptyState({ icon: 'handshake', title: 'No offers', description: 'Offers can be made once the candidate is shortlisted for a job.', compact: true }))
      return
    }
    const OPEN = ['draft', 'pending_approval', 'approved', 'sent', 'rejected']
    render(panel, html`<div data-offers-root></div>`)
    const root = $('[data-offers-root]', panel)
    render(root, html`<div class="stack">${withOffers.map(({ app, offers: list }) => html`<section class="card">
      <div class="card-header"><div><h2 class="card-title">${app.job.title}</h2><p class="card-desc">${stageLabel(app.stage)} stage</p></div>
        ${can('update') && !list.some((o) => OPEN.includes(o.status)) && !['joined', 'rejected'].includes(app.stage) ? btn('Make an offer', { size: 'sm', icon: 'handshake', attrs: html`data-offer="${app.id}"` }) : ''}</div>
      <div class="card-body stack">${list.length ? list.map((o) => html`<article class="feedback-item ${String(o.id) === String(query.offer) ? 'highlight' : ''}" data-offer-id="${o.id}">
        <div class="offer-head"><div><p class="bold">${o.designation}</p><p class="muted text-sm">${money(o.annual_ctc)} per year · joining ${formatDate(o.joining_date)}${o.expires_on ? ` · valid until ${formatDate(o.expires_on)}` : ''}</p></div>
          ${offerStatusBadge(o.status)}</div>
        ${o.status === 'pending_approval' ? html`<p class="text-sm mt-2">${ico('clock')} Waiting for the hiring manager and admin to approve.${o.approval_request_id && auth.can('approvals') ? html` <a href="#/approvals/${o.approval_request_id}">View approval</a>` : ''}</p>` : ''}
        ${o.status === 'rejected' ? html`<p class="text-sm mt-2 text-danger">Approvers did not approve this offer. Edit it and submit again, or withdraw it.</p>` : ''}
        ${o.sent_at ? html`<p class="muted text-xs mt-2">Sent ${formatDateTime(o.sent_at)}${o.responded_at ? ` · response recorded ${formatDateTime(o.responded_at)}` : ''}</p>` : ''}
        ${can('update') ? html`<div class="toolbar mt-4">
          ${['draft', 'rejected'].includes(o.status) ? btn('Edit', { size: 'sm', variant: 'outline', icon: 'pencil', attrs: html`data-edit-offer="${o.id}" data-app="${app.id}"` }) : ''}
          ${['draft', 'rejected'].includes(o.status) ? btn('Preview PDF', { size: 'sm', variant: 'outline', icon: 'file-text', attrs: html`data-pdf="${o.id}"` }) : ''}
          ${['draft', 'rejected'].includes(o.status) ? btn('Submit for approval', { size: 'sm', icon: 'send', attrs: html`data-submit-offer="${o.id}"` }) : ''}
          ${['approved', 'sent'].includes(o.status) ? btn(o.status === 'sent' ? 'Resend to candidate' : 'Email offer to candidate', { size: 'sm', icon: 'mail', attrs: html`data-send-offer="${o.id}"` }) : ''}
          ${o.status === 'sent' ? btn('Record response', { size: 'sm', variant: 'outline', icon: 'check', attrs: html`data-respond="${o.id}" data-app="${app.id}"` }) : ''}
          ${o.status === 'accepted' && app.stage !== 'joined' ? btn('Mark as joined', { size: 'sm', variant: 'success', icon: 'user-check', attrs: html`data-move="joined" data-id="${app.id}"` }) : ''}
          ${OPEN.includes(o.status) ? btn('Withdraw', { size: 'sm', variant: 'ghost', icon: 'circle-x', attrs: html`data-withdraw-offer="${o.id}"` }) : ''}
        </div>` : ''}
        ${o.document ? html`<p class="mt-2">${btn(`Download ${o.document.original_filename}`, { size: 'sm', variant: 'link', icon: 'download', attrs: html`data-download="${o.document.id}" data-name="${o.document.original_filename}"` })}</p>` : ''}
      </article>`) : html`<p class="muted text-sm">No offer yet.</p>`}</div></section>`)}</div>`)
    const offerById = (oid) => groups.flatMap((g) => g.offers.map((o) => ({ o, app: g.app }))).find((x) => String(x.o.id) === String(oid))
    on(root, 'click', '[data-edit-offer]', (e, b) => { const x = offerById(b.dataset.editOffer); offerForm({ application: x.app, offer: x.o, onDone: refreshTab }) })
    on(root, 'click', '[data-pdf]', (e, b) => withBusy(b, async () => {
      try { const o = await api.post(`${R}/offers/${b.dataset.pdf}/pdf`, {}); await download(`${R}/candidate-documents/${o.document.id}/download`, o.document.original_filename); refreshTab() } catch (err) { toast.error('Could not generate the PDF', err.message) }
    }))
    on(root, 'click', '[data-submit-offer]', async (e, b) => {
      if (!(await confirmDialog({ title: 'Send this offer for approval?', description: 'The letter PDF is generated and saved to the candidate\'s documents. The hiring manager and an admin must approve it before it can be emailed.', confirmLabel: 'Submit for approval' }))) return
      withBusy(b, async () => {
        try { const o = await api.post(`${R}/offers/${b.dataset.submitOffer}/submit`, {}); toast.success(o.status === 'approved' ? 'Offer approved' : 'Sent for approval'); refreshTab() } catch (err) { toast.error('Could not submit', err.message) }
      })
    })
    on(root, 'click', '[data-send-offer]', (e, b) => sendOfferDialog(offerById(b.dataset.sendOffer).o))
    on(root, 'click', '[data-respond]', (e, b) => offerResponse({ offer: offerById(b.dataset.respond).o, name: cand.full_name, onDone: refreshTab }))
    on(root, 'click', '[data-withdraw-offer]', async (e, b) => {
      if (!(await confirmDialog({ title: 'Withdraw this offer?', description: 'Any pending approval is cancelled. You can make a new offer afterwards.', confirmLabel: 'Withdraw offer', danger: true }))) return
      try { await api.post(`${R}/offers/${b.dataset.withdrawOffer}/withdraw`, {}); toast.success('Offer withdrawn'); refreshTab() } catch (err) { toast.error('Could not withdraw', err.message) }
    })
  }

  const sendOfferDialog = (offer) => {
    const m = openModal({
      title: 'Email the offer letter', size: 'lg', description: `To ${cand.full_name}. The approved PDF is attached.`,
      body: html`<form class="stack" novalidate data-send-form>
        ${field({ label: 'Subject', name: 'subject', required: true, value: `Offer of employment - ${offer.designation}`, attrs: 'maxlength="200"' })}
        ${field({ label: 'Message', name: 'message', type: 'textarea', required: true, attrs: 'rows="8"',
          value: `Dear ${firstName(cand.full_name)},\n\nPlease find attached your offer letter for the position of ${offer.designation}. Kindly reply to confirm your acceptance.\n\nWarm regards,\n${auth.user.full_name}` })}
        <div data-error></div></form>`,
      footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Send offer', { icon: 'send', attrs: 'data-go' })}`,
    })
    $('[data-go]', m.el).addEventListener('click', (e) => withBusy(e.currentTarget, async () => {
      const v = formData($('[data-send-form]', m.el))
      try { await api.post(`${R}/offers/${offer.id}/send`, { subject: v.subject || null, message: v.message || null }); m.close(); toast.success('Offer emailed', `To ${cand.full_name}`); refreshTab() } catch (err) {
        render($('[data-error]', m.el), alertBox('error', 'Offer not sent', err.message))
      }
    }))
  }

  // ---- Documents -------------------------------------------------------------------------
  const documents = async (panel) => {
    render(panel, html`<div class="split"><section class="card"><div class="card-header"><h2 class="card-title">Documents</h2></div><div class="card-body" data-docs>${skeletonRows(3)}</div></section>
      ${can('update') ? html`<section class="card"><div class="card-header"><h2 class="card-title">Upload</h2></div><div class="card-body stack-sm">
        <label class="field-label" for="doc-cat">Type</label><select class="select" id="doc-cat" data-cat><option value="resume">Resume (re-reads skills)</option><option value="other">Other</option></select>
        <div data-upload></div></div></section>` : ''}</div>`)
    const box = $('[data-docs]', panel)
    const load = async () => {
      try {
        const docs = await api.get(`${R}/candidates/${id}/documents`)
        render(box, docs.length ? html`<ul class="list-divided">${docs.map((d) => html`<li class="list-row">
          <span class="icon-tile tone-primary">${ico(d.category === 'offer_letter' ? 'handshake' : 'file-text')}</span>
          <div class="flex-1 min-w-0"><p class="bold truncate">${d.original_filename}</p><p class="muted text-xs">${titleCase(d.category)} · ${formatBytes(d.size_bytes)} · ${formatDate(d.created_at)}</p></div>
          ${btn(`Download ${d.original_filename}`, { variant: 'ghost', size: 'sm', icon: 'download', iconOnly: true, attrs: html`data-download="${d.id}" data-name="${d.original_filename}"` })}
          ${can('update') ? btn(`Delete ${d.original_filename}`, { variant: 'ghost', size: 'sm', icon: 'trash-2', iconOnly: true, attrs: html`data-del-doc="${d.id}" data-name="${d.original_filename}"` }) : ''}</li>`)}</ul>`
          : emptyState({ icon: 'folder-open', title: 'No documents', description: 'Resumes and offer letters appear here.', compact: true }))
      } catch (err) { render(box, alertBox('error', 'Documents unavailable', err.message)) }
    }
    const up = $('[data-upload]', panel)
    if (up) {
      fileUpload(up, { accept: ['pdf', 'docx', 'txt', 'png', 'jpg', 'jpeg'], maxSizeMB: 10, label: 'Upload a document', onUpload: async (file, progress) => {
        const fd = new FormData()
        const category = $('[data-cat]', panel).value
        fd.append('file', file)
        fd.append('category', category)
        fd.append('reparse', String(category === 'resume'))
        await upload(`${R}/candidates/${id}/documents`, fd, progress)
        toast.success('Document uploaded', file.name)
        if (category === 'resume') cand = await api.get(`${R}/candidates/${id}`)
        load()
      } })
    }
    on(box, 'click', '[data-del-doc]', async (e, b) => {
      if (!(await confirmDialog({ title: 'Delete document?', description: `"${b.dataset.name}" will be permanently deleted.`, confirmLabel: 'Delete', danger: true }))) return
      try { await api.delete(`${R}/candidate-documents/${b.dataset.delDoc}`); toast.success('Document deleted'); load() } catch (err) { toast.error('Could not delete', err.message) }
    })
    load()
  }

  // ---- Emails ----------------------------------------------------------------------------
  const emails = async (panel) => {
    render(panel, skeletonRows(3))
    let log
    try { log = await api.get(`${R}/candidates/${id}/communications`) } catch (err) { render(panel, alertBox('error', 'Emails unavailable', err.message)); return }
    if (!apps.length) await loadApps().catch(() => [])
    const active = apps.filter((a) => a.stage !== 'joined')
    render(panel, html`<section class="card"><div class="card-header"><div><h2 class="card-title">Emails to the candidate</h2>
        <p class="card-desc">Every message sent from HRMS: invites, updates, reminders, offers and rejections.</p></div>
        ${can('update') && active.length ? html`<div class="toolbar">${active.length > 1 ? html`<label class="sr-only" for="mail-app">Job</label>
          <select class="select" id="mail-app" data-mail-app>${active.map((a) => html`<option value="${a.id}">${a.job.title}</option>`)}</select>` : ''}
          ${btn('Write email', { icon: 'mail', attrs: html`data-compose="${active[0].id}"` })}</div>` : ''}</div>
      <div class="card-body">${timeline(log.map((c) => ({
        title: c.subject, meta: `${titleCase(c.kind)} · ${c.sent_by?.full_name || 'System'} · ${formatDateTime(c.sent_at)}${c.ai_drafted ? ' · AI-drafted, reviewed by HR' : ''}`,
        text: c.body, icon: c.kind === 'rejection' ? 'user-x' : c.kind === 'offer' ? 'handshake' : c.kind === 'interview_invite' ? 'calendar-plus' : 'mail',
        tone: c.kind === 'rejection' ? 'danger' : c.kind === 'offer' ? 'success' : 'info',
      })), { empty: 'No emails sent yet.' })}</div></section>`)
    $('[data-compose]', panel)?.addEventListener('click', (e) => {
      const appId = $('[data-mail-app]', panel)?.value || e.currentTarget.dataset.compose
      emailComposer({ application: appById(appId), onDone: refreshTab })
    })
  }

  // Shared actions inside the tab panels (applications + offers)
  on(tabsEl(), 'click', '[data-move]', (e, b) => withBusy(b, async () => { if (await moveApplication(appById(b.dataset.id), b.dataset.move, cand.full_name)) refreshTab() }))
  on(tabsEl(), 'click', '[data-move-select]', (e, b) => {
    const target = $(`[data-target="${b.dataset.moveSelect}"]`, tabsEl()).value
    withBusy(b, async () => { if (await moveApplication(appById(b.dataset.moveSelect), target, cand.full_name)) refreshTab() })
  })
  on(tabsEl(), 'click', '[data-schedule]', (e, b) => scheduleInterview({ application: appById(b.dataset.schedule), onDone: refreshTab }))
  on(tabsEl(), 'click', '[data-offer]', (e, b) => offerForm({ application: appById(b.dataset.offer), onDone: () => t.select('offers') }))
  on(tabsEl(), 'click', '[data-email]', (e, b) => emailComposer({ application: appById(b.dataset.email), onDone: () => t.select('emails') }))
  on(tabsEl(), 'click', '[data-download]', (e, b) => download(`${R}/candidate-documents/${b.dataset.download}/download`, b.dataset.name).catch((err) => toast.error('Download failed', err.message)))

  const interviews = (panel) => interviewList(panel, { params: { candidate_id: id }, showJob: true, showCandidate: false })
  const renderers = { applications, overview, interviews, offers, documents, emails }
  const items = [
    { id: 'applications', label: 'Applications', icon: 'briefcase' },
    { id: 'overview', label: 'Profile', icon: 'user' },
    { id: 'interviews', label: 'Interviews', icon: 'calendar-clock' },
    { id: 'offers', label: 'Offers', icon: 'handshake' },
    { id: 'documents', label: 'Documents', icon: 'file-text' },
    { id: 'emails', label: 'Emails', icon: 'mail' },
  ]
  if (!renderers[currentTab]) currentTab = 'applications'
  const t = tabs(tabsEl(), { tabs: items, active: currentTab, onChange: (tabId, panel) => { currentTab = tabId; renderers[tabId](panel) } })
}
