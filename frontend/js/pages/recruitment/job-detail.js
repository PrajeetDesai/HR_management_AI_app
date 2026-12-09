/**
 * Job detail: requisition actions (edit, approval, status), ranked applicants with
 * screening scores, matching candidates from the database, the JD, the interview
 * panel and the job's interviews.
 */
import { api } from '../../api.js'
import { auth } from '../../auth.js'
import { $, formData, html, on, render } from '../../dom.js'
import { formatDate, titleCase } from '../../format.js'
import {
  alertBox, avatar, badge, btn, chips, confirmDialog, descriptionList, emptyState, field, ico, scoreMeter, setFieldErrors, skeletonRows,
  stars, tabs, toast, withBusy,
} from '../../ui.js'
import {
  R, STAGES, budget, can, clearLookups, experienceRange, heading, jobStatusBadge, recruiters, stageBadge, years,
} from './common.js'
import { benchmarkModal, emailComposer, interviewList, moveApplication, offerForm, scheduleInterview } from './dialogs.js'
import { jobForm } from './jobs.js'

const reasonsList = (details) => {
  const reasons = details?.reasons || []
  return reasons.length ? html`<details><summary>Why this score</summary><ul class="reasons mt-2">${reasons.map((r) => html`<li>${r}</li>`)}</ul></details>` : ''
}

export async function jobDetailPage(main, { id }) {
  let job
  try { job = await api.get(`${R}/jobs/${id}`) } catch (err) {
    render(main, emptyState({ icon: 'briefcase-business', title: 'Job not found', description: err.message,
      action: html`<a class="btn btn-outline" href="#/recruitment">${ico('arrow-left')}Back to jobs</a>` }))
    return
  }
  render(main, html`<a class="back-link" href="#/recruitment">${ico('arrow-left')}All jobs</a><div data-head></div><div data-tabs></div>`)
  let currentTab = 'applicants'

  const canEditJob = () => job.status !== 'pending_approval' && job.status !== 'closed'
    && (can('update') || (job.created_by_id === auth.user.id && ['draft', 'rejected'].includes(job.status)))
  const reload = async () => { job = await api.get(`${R}/jobs/${id}`); drawHead() }

  // ---- Header: status and requisition actions -------------------------------------
  const drawHead = () => {
    const s = job.status
    const total = Object.values(job.stage_counts || {}).reduce((a, b) => a + b, 0)
    const actions = html`
      ${canEditJob() ? btn('Edit', { variant: 'outline', icon: 'pencil', attrs: 'data-edit' }) : ''}
      ${['draft', 'rejected'].includes(s) && can('create') ? btn('Submit for approval', { icon: 'send', attrs: 'data-submit' }) : ''}
      ${s === 'pending_approval' && can('create') ? btn('Withdraw request', { variant: 'outline', icon: 'undo-2', attrs: 'data-withdraw' }) : ''}
      ${job.approval_request_id && auth.can('approvals') ? html`<a class="btn btn-ghost" href="#/approvals/${job.approval_request_id}">${ico('clipboard-check')}<span>View approval</span></a>` : ''}
      ${s === 'open' && can('update') ? btn('Put on hold', { variant: 'outline', icon: 'clock', attrs: 'data-status="on_hold"' }) : ''}
      ${['on_hold', 'closed'].includes(s) && can('update') ? btn('Reopen', { variant: 'outline', icon: 'refresh-cw', attrs: 'data-status="open"' }) : ''}
      ${['open', 'on_hold'].includes(s) && can('update') ? btn('Close job', { variant: 'outline', icon: 'lock', attrs: 'data-status="closed"' }) : ''}
      ${['draft', 'rejected'].includes(s) && can('delete') ? btn('Delete', { variant: 'ghost', icon: 'trash-2', attrs: 'data-delete' }) : ''}`
    render($('[data-head]', main), html`
      ${heading(job.title, '', actions, '#/recruitment')}
      <div class="page-meta flex wrap items-center gap-2 mb-4">${jobStatusBadge(s)}<span class="mono">${job.code}</span>
        <span class="muted">· ${job.department?.name || 'No department'} · ${job.location || 'Location flexible'}${job.remote_ok ? ' (remote friendly)' : ''}</span></div>
      ${s === 'pending_approval' ? alertBox('info', 'Waiting for approval', 'Approvers have been notified. The job opens for candidates once it is approved.') : ''}
      ${s === 'rejected' ? alertBox('warning', 'Requisition not approved', 'Check the approver\'s comments, edit the requisition and submit it again.') : ''}
      ${s === 'draft' ? alertBox('info', 'Draft requisition', 'Add the job description and submit it for approval to start hiring.') : ''}
      <div class="grid-4 stagger mt-4 mb-6">
        <div class="card card-pad"><p class="muted text-sm">Openings</p><p class="text-lg bold">${job.openings}</p></div>
        <div class="card card-pad"><p class="muted text-sm">Experience</p><p class="text-lg bold">${experienceRange(job.experience_min, job.experience_max)}</p></div>
        <div class="card card-pad"><p class="muted text-sm">Budget (annual CTC)</p><p class="text-lg bold">${budget(job.salary_min, job.salary_max)}</p></div>
        <div class="card card-pad"><p class="muted text-sm">Candidates</p><p class="text-lg bold">${total}</p>
          <p class="muted text-xs">${(job.stage_counts?.interview || 0)} interviewing · ${(job.stage_counts?.offer || 0)} at offer · ${(job.stage_counts?.joined || 0)} joined</p></div>
      </div>`)
  }
  drawHead()

  const head = $('[data-head]', main)
  on(head, 'click', '[data-edit]', () => jobForm(job, async () => { await reload(); t.select('description') }))
  on(head, 'click', '[data-submit]', (e, b) => withBusy(b, async () => {
    try {
      job = await api.post(`${R}/jobs/${id}/submit`, {})
      toast.success(job.status === 'open' ? 'Requisition approved' : 'Sent for approval', job.status === 'open' ? 'The job is now open.' : 'You will be notified when it is decided.')
      drawHead()
      t.select(currentTab)
    } catch (err) { toast.error('Could not submit', err.message) }
  }))
  on(head, 'click', '[data-withdraw]', async (e, b) => {
    if (!(await confirmDialog({ title: 'Withdraw the approval request?', description: 'The requisition goes back to draft so you can edit it.', confirmLabel: 'Withdraw' }))) return
    withBusy(b, async () => {
      try { job = await api.post(`${R}/jobs/${id}/withdraw`, {}); toast.success('Request withdrawn'); drawHead() } catch (err) { toast.error('Could not withdraw', err.message) }
    })
  })
  on(head, 'click', '[data-status]', async (e, b) => {
    const to = b.dataset.status
    if (to === 'closed' && !(await confirmDialog({ title: 'Close this job?', description: 'No new candidates can be added. Existing applications stay visible.', confirmLabel: 'Close job' }))) return
    withBusy(b, async () => {
      try {
        job = await api.post(`${R}/jobs/${id}/status`, { status: to })
        clearLookups()
        toast.success({ open: 'Job reopened', on_hold: 'Job put on hold', closed: 'Job closed' }[to])
        drawHead()
      } catch (err) { toast.error('Status not changed', err.message) }
    })
  })
  on(head, 'click', '[data-delete]', async () => {
    if (!(await confirmDialog({ title: 'Delete this requisition?', description: `${job.code} ${job.title} will be permanently deleted.`, confirmLabel: 'Delete', danger: true }))) return
    try { await api.delete(`${R}/jobs/${id}`); toast.success('Requisition deleted'); location.hash = '#/recruitment' } catch (err) { toast.error('Could not delete', err.message) }
  })

  // ---- Applicants: ranked by screening score -----------------------------------------
  const applicants = async (panel) => {
    let stage = ''
    let apps = []
    const picked = new Set()
    render(panel, html`<section class="card">
      <div class="card-header"><div><h2 class="card-title">Applicants</h2>
        <p class="card-desc">Ranked by match score (skills, experience, location and resume similarity). Scores inform - every decision is yours.</p></div>
        <div class="toolbar"><label class="sr-only" for="stage-filter">Stage</label>
          <select class="select" id="stage-filter" data-stage><option value="">All stages</option>${STAGES.map((s) => html`<option value="${s.id}">${s.label}</option>`)}</select>
          ${can('update') ? btn('Screen & rank', { variant: 'outline', icon: 'gauge', attrs: 'data-screen' }) : ''}
          ${btn('Compare selected', { variant: 'outline', icon: 'scale', attrs: 'data-compare disabled' })}</div></div>
      <div data-list>${skeletonRows(4)}</div></section>`)
    const list = $('[data-list]', panel)
    const compareBtn = $('[data-compare]', panel)
    const syncCompare = () => {
      compareBtn.disabled = picked.size < 2 || picked.size > 4
      compareBtn.querySelector('span').textContent = picked.size ? `Compare selected (${picked.size})` : 'Compare selected'
    }
    const draw = () => {
      const shown = stage ? apps.filter((a) => a.stage === stage) : apps
      if (!shown.length) {
        render(list, emptyState({ icon: 'users', title: stage ? 'Nobody at this stage' : 'No applicants yet',
          description: job.status === 'open' ? 'Use "Find candidates" to add people from the database, or upload resumes from the Candidates page.' : 'Applicants can be added once the job is open.', compact: true }))
        return
      }
      render(list, html`${shown.map((a) => {
        const c = a.candidate
        const active = !['joined', 'rejected'].includes(a.stage)
        return html`<div class="applicant" data-app="${a.id}">
          <input type="checkbox" class="checkbox" data-pick="${a.id}" aria-label="Select ${c.full_name} to compare" ${picked.has(a.id) ? 'checked' : ''}>
          <div class="person">${avatar(c.full_name)}<div class="min-w-0">
            <a class="bold" href="#/recruitment/candidates/${c.id}">${c.full_name}</a>
            <p class="muted text-xs truncate">${c.current_title || 'Title not stated'} · ${years(c.total_experience)} · ${c.location || 'Location not stated'}</p>
            <div class="flex wrap items-center gap-2 mt-2">${stageBadge(a.stage)}${a.feedback_avg != null ? html`<span class="flex items-center gap-1">${stars(a.feedback_avg)}<span class="muted text-xs">${a.feedback_avg}/5</span></span>` : ''}
              ${a.has_accepted_offer ? badge('Offer accepted', 'success', { icon: 'handshake' }) : ''}</div>
            ${a.score_details?.must_have ? html`<div class="mt-2">${chips([...a.score_details.must_have.matched, ...a.score_details.must_have.missing], { match: a.score_details.must_have.matched, miss: a.score_details.must_have.missing })}</div>` : ''}
          </div></div>
          <div class="stack-sm">${scoreMeter(a.score)}${reasonsList(a.score_details)}</div>
          <div class="actions">${can('update') ? html`
            ${a.stage === 'applied' ? btn('Shortlist', { size: 'sm', icon: 'thumbs-up', attrs: html`data-move="screened" data-id="${a.id}"` }) : ''}
            ${['screened', 'interview'].includes(a.stage) && can('create') ? btn('Schedule', { size: 'sm', variant: 'outline', icon: 'calendar-plus', attrs: html`data-schedule="${a.id}"` }) : ''}
            ${a.stage === 'interview' ? btn('Make offer', { size: 'sm', variant: 'outline', icon: 'handshake', attrs: html`data-offer="${a.id}"` }) : ''}
            ${a.stage === 'offer' && a.has_accepted_offer ? btn('Mark joined', { size: 'sm', variant: 'success', icon: 'user-check', attrs: html`data-move="joined" data-id="${a.id}"` }) : ''}
            ${btn(`Email ${c.full_name}`, { size: 'sm', variant: 'ghost', icon: 'mail', iconOnly: true, attrs: html`data-email="${a.id}"` })}
            ${active ? btn(`Reject ${c.full_name}`, { size: 'sm', variant: 'ghost', icon: 'user-x', iconOnly: true, attrs: html`data-move="rejected" data-id="${a.id}"` }) : ''}
            ${a.stage === 'rejected' ? btn('Reopen', { size: 'sm', variant: 'outline', icon: 'undo-2', attrs: html`data-move="applied" data-id="${a.id}"` }) : ''}` : ''}</div>
        </div>`
      })}`)
    }
    const load = async () => {
      try { apps = await api.get(`${R}/jobs/${id}/applications`); draw() } catch (err) { render(list, alertBox('error', 'Applicants unavailable', err.message)) }
    }
    const find = (appId) => apps.find((a) => String(a.id) === String(appId))
    const refresh = async () => { await load(); reload() }
    $('[data-stage]', panel).addEventListener('change', (e) => { stage = e.target.value; draw() })
    $('[data-screen]', panel)?.addEventListener('click', (e) => withBusy(e.currentTarget, async () => {
      try { apps = await api.post(`${R}/jobs/${id}/screen`, {}); draw(); toast.success('Applicants screened', `${apps.length} resumes scored against the job description.`) } catch (err) { toast.error('Screening failed', err.message) }
    }))
    compareBtn.addEventListener('click', () => benchmarkModal(id, [...picked]))
    on(list, 'change', '[data-pick]', (e, box) => {
      const appId = Number(box.dataset.pick)
      if (box.checked && picked.size >= 4) { box.checked = false; toast.warning('Compare up to 4 candidates'); return }
      box.checked ? picked.add(appId) : picked.delete(appId)
      syncCompare()
    })
    on(list, 'click', '[data-move]', (e, b) => withBusy(b, async () => { if (await moveApplication(find(b.dataset.id), b.dataset.move)) refresh() }))
    on(list, 'click', '[data-schedule]', (e, b) => scheduleInterview({ application: find(b.dataset.schedule), onDone: refresh }))
    on(list, 'click', '[data-offer]', (e, b) => offerForm({ application: find(b.dataset.offer), job, onDone: (o) => { location.hash = `#/recruitment/candidates/${find(b.dataset.offer).candidate.id}?tab=offers&offer=${o.id}` } }))
    on(list, 'click', '[data-email]', (e, b) => emailComposer({ application: find(b.dataset.email) }))
    await load()
  }

  // ---- Find matching candidates (sourcing) -------------------------------------------------
  const matches = async (panel) => {
    if (job.status !== 'open') {
      render(panel, emptyState({ icon: 'user-search', title: 'Matching is available for open jobs', description: 'Once the requisition is approved you can search the candidate database for the best fits.', compact: true }))
      return
    }
    const picked = new Set()
    render(panel, html`<section class="card"><div class="card-header"><div><h2 class="card-title">Matching candidates</h2>
        <p class="card-desc">People in the candidate database who are not in this job yet, ranked against the job description.</p></div>
        <div class="toolbar"><label class="sr-only" for="min-score">Minimum match</label>
          <select class="select" id="min-score" data-min>${[[0, 'Any match'], [40, '40% or more'], [60, '60% or more'], [75, '75% or more']].map(([v, l]) => html`<option value="${v}">${l}</option>`)}</select>
          ${can('update') ? btn('Add selected to job', { icon: 'user-plus', attrs: 'data-add disabled' }) : ''}</div></div>
      <div data-list>${skeletonRows(4)}</div></section>`)
    const list = $('[data-list]', panel)
    const addBtn = $('[data-add]', panel)
    const load = async () => {
      render(list, skeletonRows(4))
      picked.clear()
      if (addBtn) addBtn.disabled = true
      let rows
      try { rows = await api.get(`${R}/jobs/${id}/matches`, { min_score: $('[data-min]', panel).value, limit: 25 }) } catch (err) { render(list, alertBox('error', 'Matching failed', err.message)); return }
      render(list, rows.length ? html`${rows.map((m) => {
        const c = m.candidate
        return html`<div class="applicant">
          ${can('update') ? html`<input type="checkbox" class="checkbox" data-pick="${c.id}" aria-label="Select ${c.full_name}">` : html`<span></span>`}
          <div class="person">${avatar(c.full_name)}<div class="min-w-0"><a class="bold" href="#/recruitment/candidates/${c.id}">${c.full_name}</a>
            <p class="muted text-xs truncate">${c.current_title || 'Title not stated'} · ${years(c.total_experience)} · ${c.location || 'Location not stated'}</p>
            <div class="mt-2">${chips([...m.details.must_have.matched, ...m.details.must_have.missing], { match: m.details.must_have.matched, miss: m.details.must_have.missing })}</div></div></div>
          <div class="stack-sm">${scoreMeter(m.score)}${reasonsList(m.details)}</div><div></div></div>`
      })}` : emptyState({ icon: 'user-search', title: 'No matches', description: 'Lower the minimum match, or add more candidates to the database.', compact: true }))
    }
    $('[data-min]', panel).addEventListener('change', load)
    on(list, 'change', '[data-pick]', (e, box) => { box.checked ? picked.add(Number(box.dataset.pick)) : picked.delete(Number(box.dataset.pick)); addBtn.disabled = !picked.size })
    addBtn?.addEventListener('click', (e) => withBusy(e.currentTarget, async () => {
      try {
        const created = await api.post(`${R}/jobs/${id}/applications`, { candidate_ids: [...picked], note: 'Added from matching candidates' })
        toast.success(`${created.length} candidate${created.length === 1 ? '' : 's'} added`, 'They are in the Applied stage.')
        reload()
        load()
      } catch (err) { toast.error('Could not add candidates', err.message) }
    }))
    await load()
  }

  // ---- Description --------------------------------------------------------------------
  const description = (panel) => {
    render(panel, html`<div class="split">
      <section class="card"><div class="card-header"><h2 class="card-title">Job description</h2></div>
        <div class="card-body">${job.description ? html`<p class="pre">${job.description}</p>` : html`<p class="muted">No description yet.${canEditJob() ? ' Use Edit to draft one.' : ''}</p>`}</div></section>
      <div class="stack">
        <section class="card"><div class="card-header"><h2 class="card-title">Skills</h2></div><div class="card-body stack-sm">
          <p class="field-label">Must-have</p>${job.skills_required.length ? chips(job.skills_required) : html`<p class="muted text-sm">None set</p>`}
          <p class="field-label mt-4">Preferred</p>${job.skills_preferred.length ? chips(job.skills_preferred) : html`<p class="muted text-sm">None set</p>`}</div></section>
        <section class="card"><div class="card-header"><h2 class="card-title">Details</h2></div><div class="card-body">${descriptionList([
          ['Employment type', titleCase(job.employment_type)], ['Hiring manager', job.hiring_manager?.full_name],
          ['Experience', experienceRange(job.experience_min, job.experience_max)], ['Budget', budget(job.salary_min, job.salary_max)],
          ['Created', formatDate(job.created_at)], ['Last updated', formatDate(job.updated_at)]])}</div></section>
      </div></div>`)
  }

  // ---- Interview panel (panel coordination) ----------------------------------------------
  const panelTab = async (panel) => {
    render(panel, html`<div class="split"><section class="card"><div class="card-header"><div><h2 class="card-title">Interview panel</h2>
        <p class="card-desc">Who interviews for this role and when they are usually free. Panelists can update their own availability.</p></div></div>
        <div class="card-body" data-members>${skeletonRows(3)}</div></section>
      ${can('update') ? html`<section class="card"><div class="card-header"><h2 class="card-title">Add panel member</h2></div><div class="card-body" data-add-member></div></section>` : ''}</div>`)
    const box = $('[data-members]', panel)
    let members = []
    const load = async () => {
      try { members = await api.get(`${R}/jobs/${id}/panel`) } catch (err) { render(box, alertBox('error', 'Panel unavailable', err.message)); return }
      render(box, members.length ? html`<ul class="list-divided">${members.map((p) => {
        const editable = can('update') || p.user.id === auth.user.id
        return html`<li class="list-row items-start wrap">${avatar(p.user.full_name)}
          <div class="flex-1 min-w-0"><p class="bold">${p.user.full_name} ${badge(p.panel_role, 'outline')}</p><p class="muted text-xs">${p.user.email}</p>
            <p class="text-sm mt-2">${p.availability_notes ? html`${ico('clock')} ${p.availability_notes}` : html`<span class="muted">No availability notes</span>`}</p></div>
          ${editable ? btn(`Edit availability for ${p.user.full_name}`, { variant: 'ghost', size: 'sm', icon: 'pencil', iconOnly: true, attrs: html`data-edit-member="${p.id}"` }) : ''}
          ${can('update') ? btn(`Remove ${p.user.full_name}`, { variant: 'ghost', size: 'sm', icon: 'trash-2', iconOnly: true, attrs: html`data-remove-member="${p.id}"` }) : ''}</li>`
      })}</ul>` : emptyState({ icon: 'users', title: 'No panel yet', description: 'Add the people who interview for this role. They are pre-selected when you schedule interviews.', compact: true }))
      drawAdd()
    }
    const drawAdd = async () => {
      const host = $('[data-add-member]', panel)
      if (!host) return
      const users = (await recruiters()).filter((u) => !members.some((m) => m.user.id === u.id))
      render(host, users.length ? html`<form class="stack" novalidate data-member-form>
        ${field({ label: 'Person', name: 'user_id', type: 'select', required: true, options: [{ value: '', label: 'Choose a person' }, ...users.map((u) => ({ value: u.id, label: `${u.full_name} (${titleCase(u.role)})` }))] })}
        ${field({ label: 'Panel role', name: 'panel_role', type: 'select', value: 'Interviewer', options: ['Interviewer', 'Technical', 'Hiring manager', 'HR', 'Bar raiser'].map((r) => ({ value: r, label: r })) })}
        ${field({ label: 'Availability', name: 'availability_notes', type: 'textarea', placeholder: 'e.g. Tue & Thu afternoons; not available 20–24 Dec', attrs: 'rows="3" maxlength="2000"' })}
        ${btn('Add to panel', { type: 'submit', icon: 'user-plus' })}</form>` : html`<p class="muted text-sm">Everyone with recruitment access is already on the panel.</p>`)
      $('[data-member-form]', host)?.addEventListener('submit', (e) => {
        e.preventDefault()
        const form = e.currentTarget
        const v = formData(form)
        if (!v.user_id) return setFieldErrors(form, { user_id: 'Choose a person' })
        withBusy($('button[type=submit]', form), async () => {
          try { await api.post(`${R}/jobs/${id}/panel`, { user_id: Number(v.user_id), panel_role: v.panel_role, availability_notes: v.availability_notes || '' }); toast.success('Added to the panel'); load() } catch (err) { toast.error('Could not add', err.message) }
        })
      })
    }
    on(box, 'click', '[data-edit-member]', (e, b) => {
      const p = members.find((m) => String(m.id) === b.dataset.editMember)
      const li = b.closest('li')
      render(li, html`<form class="stack w-full" novalidate data-avail-form>
        ${can('update') ? field({ label: `Panel role for ${p.user.full_name}`, name: 'panel_role', value: p.panel_role, attrs: 'maxlength="60"' }) : ''}
        ${field({ label: `Availability for ${p.user.full_name}`, name: 'availability_notes', type: 'textarea', value: p.availability_notes, attrs: 'rows="3" maxlength="2000"' })}
        <div class="toolbar">${btn('Save', { type: 'submit', size: 'sm', icon: 'save' })}${btn('Cancel', { variant: 'outline', size: 'sm', attrs: 'data-cancel-edit' })}</div></form>`)
      $('textarea', li).focus()
      $('[data-cancel-edit]', li).addEventListener('click', load)
      $('[data-avail-form]', li).addEventListener('submit', (ev) => {
        ev.preventDefault()
        const v = formData(ev.currentTarget)
        const body = can('update') ? { panel_role: v.panel_role || p.panel_role, availability_notes: v.availability_notes } : { availability_notes: v.availability_notes }
        withBusy($('button[type=submit]', li), async () => {
          try { await api.patch(`${R}/panel/${p.id}`, body); toast.success('Availability updated'); load() } catch (err) { toast.error('Could not save', err.message) }
        })
      })
    })
    on(box, 'click', '[data-remove-member]', async (e, b) => {
      const p = members.find((m) => String(m.id) === b.dataset.removeMember)
      if (!(await confirmDialog({ title: `Remove ${p.user.full_name}?`, description: 'They stay on interviews already scheduled.', confirmLabel: 'Remove', danger: true }))) return
      try { await api.delete(`${R}/panel/${p.id}`); toast.success('Removed from the panel'); load() } catch (err) { toast.error('Could not remove', err.message) }
    })
    await load()
  }

  const interviews = (panel) => interviewList(panel, { params: { job_id: id }, showCandidate: true, onChange: reload })

  const items = [
    { id: 'applicants', label: 'Applicants', icon: 'users' },
    { id: 'matches', label: 'Find candidates', icon: 'user-search' },
    { id: 'description', label: 'Description', icon: 'file-text' },
    { id: 'panel', label: 'Panel', icon: 'user-cog' },
    { id: 'interviews', label: 'Interviews', icon: 'calendar-clock' },
  ]
  const renderers = { applicants, matches, description, panel: panelTab, interviews }
  const t = tabs($('[data-tabs]', main), {
    tabs: items, active: job.status === 'draft' ? 'description' : 'applicants',
    onChange: (tabId, panel) => { currentTab = tabId; renderers[tabId](panel) },
  })
}
