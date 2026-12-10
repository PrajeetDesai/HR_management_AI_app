/**
 * Recruitment dialogs used by several screens: stage moves and rejection,
 * interview scheduling (clash check, free slots, .ics invite), interviewer
 * feedback, follow-up emails, offers and candidate comparison.
 *
 * Every decision here (shortlist, reject, offer, send) is an explicit click
 * by a person - nothing is decided automatically.
 */
import { api, download } from '../../api.js'
import { auth } from '../../auth.js'
import { $, $$, formData, html, on, render } from '../../dom.js'
import { formatDateTime, titleCase } from '../../format.js'
import {
  alertBox, badge, btn, checkboxGroup, checkedValues, chips, confirmDialog, emptyState, field, ico, openModal, ratingInput, scoreMeter,
  setFieldErrors, skeletonRows, stars, toast, withBusy,
} from '../../ui.js'
import {
  MODES, R, RATING_AREAS, RECOMMENDATIONS, budget, can, money, recruiters, stageBadge, stageLabel, toLocalInput, withOffset, years,
} from './common.js'

const errorText = (err) => (err.fields && Object.keys(err.fields).length ? 'Please fix the highlighted fields.' : err.message)

// ===========================================================================
// Stage moves & rejection
// ===========================================================================
const REJECT_REASONS = ['Skills do not match the role', 'Not enough relevant experience', 'Salary expectation above budget',
  'Notice period too long', 'Did not clear the interview', 'Candidate withdrew', 'Position filled']

/** Ask for a rejection reason. Resolves to the reason text, or null if cancelled. */
export function rejectDialog({ name }) {
  return new Promise((resolve) => {
    let result = null
    const m = openModal({
      title: `Reject ${name}?`, size: 'sm',
      description: 'The reason is saved in the stage history. You can reopen the application later.',
      body: html`<form class="stack" novalidate data-reject>
        ${field({ label: 'Reason', name: 'reason', type: 'select', required: true,
          options: [{ value: '', label: 'Choose a reason' }, ...REJECT_REASONS.map((r) => ({ value: r, label: r })), { value: 'other', label: 'Other (describe below)' }] })}
        ${field({ label: 'Note', name: 'note', type: 'textarea', hint: 'Optional, unless you chose "Other".', attrs: 'rows="3" maxlength="1000"' })}</form>`,
      footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Reject candidate', { variant: 'danger', icon: 'user-x', attrs: 'data-confirm' })}`,
      onClose: () => resolve(result),
    })
    const form = $('[data-reject]', m.el)
    const submit = () => {
      const v = formData(form)
      if (!v.reason) return setFieldErrors(form, { reason: 'Choose a reason' })
      if (v.reason === 'other' && !v.note) return setFieldErrors(form, { note: 'Describe the reason' })
      result = v.reason === 'other' ? v.note : [v.reason, v.note].filter(Boolean).join(' – ')
      m.close()
    }
    $('[data-confirm]', m.el).addEventListener('click', submit)
    form.addEventListener('submit', (e) => { e.preventDefault(); submit() })
  })
}

/**
 * Move an application to another stage through the API (with stage history).
 * Rejection asks for a reason; "Joined" needs an accepted offer.
 * Returns the updated application, or null if nothing changed.
 */
export async function moveApplication(app, stage, name = app.candidate?.full_name || 'Candidate') {
  let reason = null
  if (stage === 'rejected') {
    reason = await rejectDialog({ name })
    if (!reason) return null
  }
  if (stage === 'joined' && !app.has_accepted_offer) {
    toast.error('Accepted offer required', 'Record the candidate\'s acceptance on their offer before marking them as joined.')
    return null
  }
  try {
    const out = await api.post(`${R}/applications/${app.id}/move`, { stage, reason })
    toast.success(stage === 'rejected' ? 'Candidate rejected' : `Moved to ${stageLabel(stage)}`,
      stage === 'joined' ? `${name}: onboarding has started - see Onboarding.` : name)
    return out
  } catch (err) {
    toast.error('Stage not changed', err.message)
    return null
  }
}

// ===========================================================================
// Interview scheduling (1.5) and panel selection (1.6)
// ===========================================================================
function defaultStart() {
  const d = new Date()
  d.setDate(d.getDate() + (d.getDay() === 5 ? 3 : d.getDay() === 6 ? 2 : 1))
  d.setHours(11, 0, 0, 0)
  return toLocalInput(d.toISOString())
}

function clashReport(res) {
  const all = [...res.clashes.map((c) => html`<li><strong>${c.title}</strong> · ${formatDateTime(c.starts_at)} · ${c.who.join(', ')}</li>`),
    ...res.external_clashes.map((c) => html`<li><strong>Busy in calendar</strong> · ${c.email} · ${formatDateTime(c.starts_at)}</li>`)]
  const checked = res.calendars_checked.length ? `HRMS and ${res.calendars_checked.map(titleCase).join(' / ')} calendars checked.` : 'Checked against interviews already in HRMS.'
  const warn = res.warnings.length ? html`<p class="text-xs">${res.warnings.join(' ')}</p>` : ''
  return all.length
    ? alertBox('error', 'This slot clashes', html`<ul class="stack-sm">${all}</ul><p class="text-xs mt-2">${checked}</p>${warn}`)
    : alertBox('success', `Free at ${res.local_time}`, html`${checked}${warn}`)
}

/**
 * Schedule a new interview for an application, or reschedule an existing one.
 * scheduleInterview({ application, onDone })  |  scheduleInterview({ interview, onDone })
 */
export async function scheduleInterview({ application = null, interview = null, onDone }) {
  const appId = interview ? interview.application_id : application.id
  const job = interview ? interview.job : application.job
  const cand = interview ? interview.candidate : application.candidate
  const m = openModal({
    title: interview ? 'Reschedule interview' : 'Schedule interview', size: 'lg',
    description: `${cand.full_name} · ${job.title}`,
    body: skeletonRows(5),
    footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn(interview ? 'Save new time' : 'Schedule interview', { icon: 'calendar-plus', attrs: 'data-save' })}`,
  })
  let users = []
  let panel = []
  try { [users, panel] = await Promise.all([recruiters(), api.get(`${R}/jobs/${job.id}/panel`)]) } catch (err) {
    render(m.body, alertBox('error', 'Could not load the panel', err.message))
    return
  }
  const onPanel = new Map(panel.map((p) => [p.user.id, p]))
  const chosen = new Set(interview ? interview.panel.map((u) => u.id) : panel.map((p) => p.user.id))
  users = [...users].sort((a, b) => (onPanel.has(b.id) - onPanel.has(a.id)) || a.full_name.localeCompare(b.full_name))
  const hint = (u) => {
    const p = onPanel.get(u.id)
    return p ? `${p.panel_role}${p.availability_notes ? ` · ${p.availability_notes}` : ''}` : `${titleCase(u.role)} · not on this job's panel`
  }

  render(m.body, html`<form class="stack" novalidate data-iv-form>
    <div class="grid-2">
      ${field({ label: 'Round', name: 'round_name', value: interview?.round_name || 'Technical interview', required: true, attrs: 'maxlength="80"' })}
      ${field({ label: 'Start', name: 'starts_at', type: 'datetime-local', required: true, value: interview ? toLocalInput(interview.starts_at) : defaultStart(), hint: 'Your local time.' })}
      ${field({ label: 'Duration', name: 'duration_minutes', type: 'select', value: interview ? Math.round((new Date(interview.ends_at) - new Date(interview.starts_at)) / 60000) : 60,
        options: [30, 45, 60, 90, 120].map((n) => ({ value: n, label: `${n} minutes` })) })}
      ${interview ? '' : field({ label: 'Mode', name: 'mode', type: 'select', value: 'video', options: Object.entries(MODES).map(([value, label]) => ({ value, label })) })}
    </div>
    ${field({ label: 'Meeting link or room', name: 'location', value: interview?.location || '', placeholder: 'https://meet.example.com/… or Conference room 2', attrs: 'maxlength="300"' })}
    ${interview
      ? html`<div><p class="field-label">Panel</p><p>${interview.panel.map((u) => u.full_name).join(', ')}</p></div>`
      : checkboxGroup({ name: 'panel', legend: 'Interview panel', required: true, options: users.map((u) => ({ value: u.id, label: u.full_name, hint: hint(u), checked: chosen.has(u.id) })) })}
    <div class="toolbar">${btn('Check availability', { variant: 'outline', size: 'sm', icon: 'calendar-check', attrs: 'data-check' })}
      ${btn('Suggest free slots', { variant: 'outline', size: 'sm', icon: 'sparkles', attrs: 'data-suggest' })}</div>
    <div class="result-box" data-result aria-live="polite"></div>
    <div class="slot-list" data-slots></div>
    ${interview ? '' : field({ label: 'Notes for the panel', name: 'notes', type: 'textarea', attrs: 'rows="2" maxlength="2000"' })}
    <label class="check-inline"><input type="checkbox" class="checkbox" name="send_invite" checked> Email a calendar invite (.ics) to the candidate and panel</label>
    <div data-error></div></form>`)

  const form = $('[data-iv-form]', m.body)
  const result = $('[data-result]', form)
  const panelIds = () => (interview ? interview.panel.map((u) => u.id) : checkedValues(form, 'panel').map(Number))
  const startISO = () => withOffset(form.elements.starts_at.value)

  $('[data-check]', form).addEventListener('click', (e) => withBusy(e.currentTarget, async () => {
    if (!startISO()) return setFieldErrors(form, { starts_at: 'Pick a date and time' })
    try {
      const res = await api.post(`${R}/interviews/check`, { application_id: appId, starts_at: startISO(), duration_minutes: Number(form.elements.duration_minutes.value),
        panel_user_ids: panelIds(), exclude_interview_id: interview?.id || null })
      render(result, clashReport(res))
    } catch (err) { render(result, alertBox('error', 'Could not check availability', err.message)) }
  }))
  $('[data-suggest]', form).addEventListener('click', (e) => withBusy(e.currentTarget, async () => {
    try {
      const res = await api.get(`${R}/interviews/suggest`, { application_id: appId, panel: panelIds().join(','), duration_minutes: form.elements.duration_minutes.value })
      render($('[data-slots]', form), res.slots.length
        ? html`<p class="muted text-xs w-full">Free for the candidate and the selected panel - pick one:</p>${res.slots.map((s) =>
          btn(s.label, { variant: 'outline', size: 'sm', attrs: html`data-slot="${s.starts_at}" aria-pressed="false"` }))}`
        : html`<p class="muted text-xs">No free slots in the next week. Try fewer panel members or a shorter duration.</p>`)
    } catch (err) { render(result, alertBox('error', 'Could not suggest slots', err.message)) }
  }))
  on(form, 'click', '[data-slot]', (e, b) => {
    form.elements.starts_at.value = toLocalInput(b.dataset.slot)
    $$('[data-slot]', form).forEach((x) => x.setAttribute('aria-pressed', String(x === b)))
    render(result, '')
  })

  const save = () => withBusy($('[data-save]', m.el), async () => {
    setFieldErrors(form, {})
    render($('[data-error]', form), '')
    const v = formData(form)
    const starts = startISO()
    const errors = {}
    if (!v.round_name) errors.round_name = 'Enter the round name'
    if (!starts) errors.starts_at = 'Pick a date and time'
    else if (new Date(starts) < new Date()) errors.starts_at = 'Pick a time in the future'
    if (!interview && !panelIds().length) errors.panel = 'Choose at least one interviewer'
    if (Object.keys(errors).length) return setFieldErrors(form, errors)
    const send = form.elements.send_invite.checked
    try {
      const saved = interview
        ? await api.patch(`${R}/interviews/${interview.id}`, { starts_at: starts, duration_minutes: Number(v.duration_minutes), location: v.location || null, send_invite: send })
        : await api.post(`${R}/interviews`, { application_id: appId, round_name: v.round_name, starts_at: starts, duration_minutes: Number(v.duration_minutes),
          mode: v.mode, location: v.location || null, panel_user_ids: panelIds(), notes: v.notes || null, send_invite: send })
      m.close()
      toast.success(interview ? 'Interview rescheduled' : 'Interview scheduled', send ? 'Calendar invite emailed to the candidate and panel.' : '')
      onDone?.(saved)
    } catch (err) {
      setFieldErrors(form, err.fields)
      render($('[data-error]', form), alertBox('error', err.status === 409 ? 'Slot not available' : 'Could not save', errorText(err)))
    }
  })
  $('[data-save]', m.el).addEventListener('click', save)
  form.addEventListener('submit', (e) => { e.preventDefault(); save() })
}

// ===========================================================================
// Interviewer feedback (1.7)
// ===========================================================================
export function feedbackForm({ interview, mine = null, onDone }) {
  const m = openModal({
    title: 'Interview feedback', size: 'lg',
    description: `${interview.candidate.full_name} · ${interview.round_name} · ${formatDateTime(interview.starts_at)}`,
    body: html`<form class="stack" novalidate data-fb-form>
      <div class="rating-grid">${RATING_AREAS.map((a) => ratingInput({ name: a.id, label: a.label, value: mine?.ratings?.[a.id] || 0 }))}</div>
      ${field({ label: 'Recommendation', name: 'recommendation', type: 'select', required: true, value: mine?.recommendation || '',
        options: [{ value: '', label: 'Choose a recommendation' }, ...Object.entries(RECOMMENDATIONS).map(([value, [label]]) => ({ value, label }))] })}
      ${field({ label: 'Comments', name: 'comments', type: 'textarea', value: mine?.comments || '', hint: 'Strengths, concerns and evidence from the interview.', attrs: 'rows="5" maxlength="5000"' })}
      <div data-error></div></form>`,
    footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn(mine ? 'Update feedback' : 'Submit feedback', { icon: 'send', attrs: 'data-save' })}`,
  })
  const form = $('[data-fb-form]', m.body)
  const save = () => withBusy($('[data-save]', m.el), async () => {
    const v = formData(form)
    const ratings = Object.fromEntries(RATING_AREAS.filter((a) => v[a.id]).map((a) => [a.id, Number(v[a.id])]))
    if (!Object.keys(ratings).length) return render($('[data-error]', form), alertBox('error', 'Rate at least one area'))
    if (!v.recommendation) return setFieldErrors(form, { recommendation: 'Choose a recommendation' })
    try {
      const fb = await api.post(`${R}/interviews/${interview.id}/feedback`, { ratings, recommendation: v.recommendation, comments: v.comments || '' })
      m.close()
      toast.success('Feedback saved', 'Thank you - HR can now see your ratings.')
      onDone?.(fb)
    } catch (err) { render($('[data-error]', form), alertBox('error', 'Could not save feedback', errorText(err))) }
  })
  $('[data-save]', m.el).addEventListener('click', save)
  form.addEventListener('submit', (e) => { e.preventDefault(); save() })
}

/** Read-only list of feedback for one interview. */
export function feedbackList(items) {
  if (!items.length) return html`<p class="muted text-sm">No feedback yet.</p>`
  return html`${items.map((f) => html`<div class="feedback-item">
    <div class="flex items-center justify-between wrap gap-2"><span class="bold">${f.reviewer?.full_name || 'Former user'}</span>
      <span class="flex items-center gap-2">${stars(f.overall)}${badge(...(RECOMMENDATIONS[f.recommendation] || [f.recommendation, 'outline']))}</span></div>
    <p class="ratings mt-2">${RATING_AREAS.filter((a) => f.ratings[a.id]).map((a) => html`<span>${a.label}: <strong>${f.ratings[a.id]}/5</strong></span>`)}</p>
    ${f.comments ? html`<p class="pre text-sm mt-2">${f.comments}</p>` : ''}</div>`)}`
}

// ===========================================================================
// Follow-up email (1.11): AI or template draft -> HR edits -> HR sends
// ===========================================================================
const EMAIL_KINDS = [
  { value: 'status_update', label: 'Status update' },
  { value: 'reminder', label: 'Interview reminder' },
  { value: 'general_reminder', label: 'Reminder (documents / reply)' },
  { value: 'rejection', label: 'Rejection' },
]

export function emailComposer({ application, kind = 'status_update', onDone }) {
  const name = application.candidate.full_name
  let aiDrafted = false
  const m = openModal({
    title: `Email ${name}`, size: 'lg',
    description: 'Start from the template or draft with AI, review and edit, then send. Nothing is sent until you click Send.',
    body: html`<form class="stack" novalidate data-mail-form>
      <div class="inline-form">${field({ label: 'Type of email', name: 'kind', type: 'select', value: kind, options: EMAIL_KINDS })}
        ${btn('Draft with AI', { variant: 'outline', icon: 'sparkles', attrs: 'data-draft' })}</div>
      <p class="muted text-xs" data-source aria-live="polite"></p>
      ${field({ label: 'Subject', name: 'subject', required: true, attrs: 'maxlength="200"' })}
      ${field({ label: 'Message', name: 'body', type: 'textarea', required: true, attrs: 'rows="12"' })}
      <div data-error></div></form>`,
    footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Send email', { icon: 'send', attrs: 'data-send' })}`,
  })
  const form = $('[data-mail-form]', m.body)
  // Opening the dialog (or changing the type) fills in the template at once; the AI writes only when asked,
  // because a local AI model can take a few minutes.
  const source = $('[data-source]', form)
  const draft = (button, ai) => withBusy(button, async () => {
    render($('[data-error]', form), '')
    if (ai) render(source, html`${ico('sparkles')} Writing with AI - this can take a few minutes.`)
    try {
      const d = await api.post(`${R}/applications/${application.id}/draft-email`, { kind: form.elements.kind.value, use_ai: ai })
      form.elements.subject.value = d.subject
      form.elements.body.value = d.body
      aiDrafted = d.source === 'ai'
      render(source, html`${ico(aiDrafted ? 'sparkles' : 'file-text')} ${aiDrafted ? 'AI draft' : ai ? 'Template draft (AI is off or unavailable)' : 'Template draft'} - please review before sending.`)
    } catch (err) {
      render(source, '')
      render($('[data-error]', form), alertBox('error', 'Could not draft the email', err.message))
    }
  })
  $('[data-draft]', form).addEventListener('click', (e) => draft(e.currentTarget, true))
  form.elements.kind.addEventListener('change', () => draft($('[data-draft]', form), false))
  const send = () => withBusy($('[data-send]', m.el), async () => {
    const v = formData(form)
    const errors = {}
    if (!v.subject) errors.subject = 'Enter a subject'
    if (!v.body) errors.body = 'Write the message'
    if (Object.keys(errors).length) return setFieldErrors(form, errors)
    try {
      const log = await api.post(`${R}/applications/${application.id}/send-email`, { kind: v.kind, subject: v.subject, body: v.body, ai_drafted: aiDrafted })
      m.close()
      toast.success('Email sent', `To ${name}`)
      onDone?.(log)
    } catch (err) { render($('[data-error]', form), alertBox('error', 'Email not sent', errorText(err))) }
  })
  $('[data-send]', m.el).addEventListener('click', send)
  form.addEventListener('submit', (e) => { e.preventDefault(); send() })
  draft($('[data-draft]', form), false)
}

// ===========================================================================
// Offers (1.10)
// ===========================================================================
/** Create (application) or edit (offer) an offer. The letter text starts from the editable template. */
export async function offerForm({ application, job = null, offer = null, onDone }) {
  const m = openModal({
    title: offer ? 'Edit offer' : 'Make an offer', size: 'lg',
    description: `${application.candidate.full_name} · ${application.job.title}. Approval is required before the letter can be emailed.`,
    body: skeletonRows(5),
    footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn(offer ? 'Save offer' : 'Create offer', { icon: 'file-pen-line', attrs: 'data-save' })}`,
  })
  let tpl
  try {
    tpl = await api.get(`${R}/offer-template`)
    job = job || await api.get(`${R}/jobs/${application.job.id}`)
  } catch (err) { render(m.body, alertBox('error', 'Could not load the offer template', err.message)); return }
  const join = new Date(Date.now() + 30 * 864e5).toISOString().slice(0, 10)
  const expires = new Date(Date.now() + 7 * 864e5).toISOString().slice(0, 10)
  render(m.body, html`<form class="stack" novalidate data-offer-form>
    <div class="grid-2">
      ${field({ label: 'Designation', name: 'designation', required: true, value: offer?.designation || job.title, attrs: 'maxlength="150"' })}
      ${field({ label: 'Annual CTC (₹)', name: 'annual_ctc', type: 'number', required: true, value: offer?.annual_ctc || job.salary_max || '', hint: `Budget: ${budget(job.salary_min, job.salary_max)}`, attrs: 'min="1" step="1000"' })}
      ${field({ label: 'Joining date', name: 'joining_date', type: 'date', required: true, value: offer?.joining_date || join })}
      ${field({ label: 'Offer valid until', name: 'expires_on', type: 'date', value: offer ? offer.expires_on || '' : expires })}
    </div>
    ${field({ label: 'Offer letter', name: 'body', type: 'textarea', required: true, value: offer?.body || tpl.body, attrs: 'rows="14"',
      hint: 'Placeholders in {braces} are filled in when the PDF is generated.' })}
    <details><summary>Available placeholders</summary><ul class="reasons mt-2">${Object.entries(tpl.placeholders).map(([k, d]) => html`<li><span class="mono">{${k}}</span> – ${d}</li>`)}</ul></details>
    <div data-warn></div><div data-error></div></form>`)
  const form = $('[data-offer-form]', m.body)
  const warn = () => {
    const ctc = Number(form.elements.annual_ctc.value)
    render($('[data-warn]', form), job.salary_max && ctc > job.salary_max
      ? alertBox('warning', 'Above budget', `This offer is ${Math.round(((ctc - job.salary_max) / job.salary_max) * 100)}% above the maximum budget of ${money(job.salary_max)}. Approvers will see this.`) : '')
  }
  form.elements.annual_ctc.addEventListener('input', warn)
  warn()
  const save = () => withBusy($('[data-save]', m.el), async () => {
    const v = formData(form)
    const errors = {}
    if (!v.designation) errors.designation = 'Enter the designation'
    if (!(Number(v.annual_ctc) > 0)) errors.annual_ctc = 'Enter the annual CTC'
    if (!v.joining_date) errors.joining_date = 'Pick the joining date'
    if (v.expires_on && v.joining_date && v.expires_on > v.joining_date) errors.expires_on = 'The offer should expire before the joining date'
    if (!v.body || v.body.length < 20) errors.body = 'Write the offer letter'
    if (Object.keys(errors).length) return setFieldErrors(form, errors)
    const payload = { designation: v.designation, annual_ctc: Number(v.annual_ctc), joining_date: v.joining_date, expires_on: v.expires_on || null, body: v.body }
    try {
      const saved = offer ? await api.patch(`${R}/offers/${offer.id}`, payload) : await api.post(`${R}/applications/${application.id}/offers`, payload)
      m.close()
      toast.success(offer ? 'Offer updated' : 'Offer created', 'Generate the PDF and send it for approval when ready.')
      onDone?.(saved)
    } catch (err) {
      setFieldErrors(form, err.fields)
      render($('[data-error]', form), alertBox('error', 'Could not save the offer', errorText(err)))
    }
  })
  $('[data-save]', m.el).addEventListener('click', save)
}

/** Record the candidate's decision on a sent offer (always a human click). */
export function offerResponse({ offer, name, onDone }) {
  const m = openModal({
    title: 'Record candidate response', size: 'sm', description: `${name} · ${offer.designation}`,
    body: html`<form class="stack" novalidate data-resp-form>
      <fieldset class="field"><legend class="field-label">Decision</legend><div class="check-group">
        <label class="check-item"><input type="radio" name="decision" value="accepted"><span class="bold">Accepted the offer</span></label>
        <label class="check-item"><input type="radio" name="decision" value="declined"><span class="bold">Declined the offer</span></label></div></fieldset>
      ${field({ label: 'Note', name: 'note', type: 'textarea', attrs: 'rows="3" maxlength="1000"' })}<div data-error></div></form>`,
    footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Save response', { icon: 'check', attrs: 'data-save' })}`,
  })
  const form = $('[data-resp-form]', m.body)
  $('[data-save]', m.el).addEventListener('click', (e) => withBusy(e.currentTarget, async () => {
    const v = formData(form)
    if (!v.decision) return render($('[data-error]', form), alertBox('error', 'Choose the candidate\'s decision'))
    try {
      const saved = await api.post(`${R}/offers/${offer.id}/respond`, { decision: v.decision, note: v.note || null })
      m.close()
      toast.success(v.decision === 'accepted' ? 'Offer accepted' : 'Offer declined', v.decision === 'accepted' ? 'You can now move the candidate to Joined on their joining day.' : '')
      onDone?.(saved)
    } catch (err) { render($('[data-error]', form), alertBox('error', 'Could not save', err.message)) }
  }))
}

// ===========================================================================
// Candidate benchmarking (1.8)
// ===========================================================================
export async function benchmarkModal(jobId, applicationIds) {
  const m = openModal({ title: 'Compare candidates', size: 'xl', description: 'Side by side for this job. Use it to inform - not replace - your decision.', body: skeletonRows(6) })
  let data
  try { data = await api.get(`${R}/jobs/${jobId}/benchmark`, { ids: applicationIds.join(',') }) } catch (err) {
    render(m.body, emptyState({ icon: 'circle-alert', title: 'Comparison unavailable', description: err.message, compact: true }))
    return
  }
  const c = data.candidates
  const best = (fn, pick = Math.max) => {
    const vals = c.map(fn).filter((v) => v != null)
    return vals.length > 1 ? pick(...vals) : null
  }
  const topScore = best((x) => x.score)
  const topExp = best((x) => x.experience)
  const topFb = best((x) => x.feedback_avg)
  const row = (label, cell, isBest = () => false) => html`<tr><th scope="row">${label}</th>${c.map((x) => html`<td class="${isBest(x) ? 'best' : ''}">${cell(x)}</td>`)}</tr>`
  const salaryCell = (x) => {
    if (!data.salary_visible) return html`<span class="muted">Hidden (needs sensitive-data access)</span>`
    if (x.expected_salary == null) return html`<span class="muted">Not shared</span>`
    const b = x.budget
    return html`${money(x.expected_salary)}${b ? html`<br>${badge(b.within ? 'Within budget' : `${b.diff_percent}% over budget`, b.within ? 'success' : 'warning')}` : ''}`
  }
  render(m.body, html`<div class="stack">
    <p class="muted text-sm">${data.job.title} · must-have: ${data.job.skills_required.join(', ') || 'none set'}${data.salary_visible ? ` · budget ${budget(data.job.salary_min, data.job.salary_max)}` : ''}</p>
    <div class="compare-wrap"><table class="compare"><caption class="sr-only">Candidate comparison</caption>
      <thead><tr><th scope="col"><span class="sr-only">Criteria</span></th>${c.map((x) => html`<th scope="col"><a href="#/recruitment/candidates/${x.candidate_id}">${x.name}</a></th>`)}</tr></thead>
      <tbody>
        ${row('Stage', (x) => stageBadge(x.stage))}
        ${row('Match score', (x) => scoreMeter(x.score), (x) => x.score != null && x.score === topScore)}
        ${row('Experience', (x) => years(x.experience), (x) => x.experience != null && x.experience === topExp)}
        ${row('Must-have skills', (x) => html`${chips([...x.skills_matched, ...x.skills_missing], { match: x.skills_matched, miss: x.skills_missing })}
          <p class="muted text-xs mt-2">${x.skills_matched.length} of ${x.skills_matched.length + x.skills_missing.length} matched</p>`,
          (x) => x.skills_missing.length === 0 && x.skills_matched.length > 0)}
        ${row('Other skills', (x) => (x.skills_other.length ? chips(x.skills_other) : html`<span class="muted">—</span>`))}
        ${row('Expected salary', salaryCell, (x) => data.salary_visible && x.budget?.within && x.expected_salary === best((y) => (y.budget?.within ? y.expected_salary : null), Math.min))}
        ${row('Location', (x) => x.location || '—')}
        ${row('Notice period', (x) => (x.notice_period_days == null ? '—' : `${x.notice_period_days} days`))}
        ${row('Interview feedback', (x) => (x.feedback_count ? html`${stars(x.feedback_avg)} <span class="muted text-xs">${x.feedback_avg}/5 from ${x.feedback_count}</span>
          <p class="text-xs mt-2">${Object.entries(x.recommendations).map(([k, n]) => `${RECOMMENDATIONS[k]?.[0] || k}: ${n}`).join(' · ')}</p>` : html`<span class="muted">No feedback yet</span>`),
          (x) => x.feedback_avg != null && x.feedback_avg === topFb)}
        ${row('Why this score', (x) => html`<ul class="reasons">${x.reasons.slice(0, 5).map((r) => html`<li>${r}</li>`)}</ul>`)}
      </tbody></table></div>
    <p class="muted text-xs">${ico('info')} Highlighted cells are the strongest value in each row.</p></div>`)
}


// ===========================================================================
// Interview list (job detail + candidate profile): feedback, reschedule, cancel, .ics
// ===========================================================================
const IV_STATUS = { scheduled: ['Scheduled', 'info'], completed: ['Completed', 'success'], cancelled: ['Cancelled', 'secondary'] }

/** interviewList(el, { params: { job_id } | { candidate_id }, showJob, showCandidate, onChange }) */
export async function interviewList(host, { params, showJob = false, showCandidate = true, onChange }) {
  // A fresh root per call, so re-rendering a tab never stacks event listeners.
  render(host, html`<div data-iv-root>${skeletonRows(3)}</div>`)
  const container = $('[data-iv-root]', host)
  let items = []
  const me = auth.user
  const canSchedule = can('create')
  const load = async () => {
    try { items = await api.get(`${R}/interviews`, params) } catch (err) { render(container, alertBox('error', 'Interviews unavailable', err.message)); return }
    draw()
  }
  const draw = () => {
    if (!items.length) {
      render(container, emptyState({ icon: 'calendar-clock', title: 'No interviews yet', description: 'Scheduled interviews and the panel\'s feedback appear here.', compact: true }))
      return
    }
    render(container, html`<div class="stack">${items.map((iv) => {
      const mine = iv.feedback.find((f) => f.reviewer?.id === me?.id)
      const upcoming = iv.status === 'scheduled'
      return html`<article class="card app-card" data-iv="${iv.id}">
        <div class="offer-head"><div class="min-w-0">
          <p class="bold">${iv.round_name}${showCandidate ? html` · <a href="#/recruitment/candidates/${iv.candidate.id}">${iv.candidate.full_name}</a>` : ''}</p>
          <p class="muted text-sm">${formatDateTime(iv.starts_at)} – ${new Date(iv.ends_at).toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit' })}
            · ${MODES[iv.mode] || iv.mode}${iv.location ? ` · ${iv.location}` : ''}${showJob ? ` · ${iv.job.title}` : ''}</p>
          <p class="muted text-xs">Panel: ${iv.panel.map((u) => u.full_name).join(', ') || '—'}</p></div>
          ${badge(...(IV_STATUS[iv.status] || [iv.status, 'outline']), { dot: true })}</div>
        ${iv.notes ? html`<p class="pre text-sm mt-2">${iv.notes}</p>` : ''}
        <div class="toolbar mt-4">
          ${iv.can_give_feedback && iv.status !== 'cancelled' ? btn(mine ? 'Edit my feedback' : 'Give feedback', { size: 'sm', icon: 'star', attrs: html`data-feedback="${iv.id}"` }) : ''}
          ${upcoming && canSchedule ? btn('Reschedule', { variant: 'outline', size: 'sm', icon: 'calendar-days', attrs: html`data-reschedule="${iv.id}"` }) : ''}
          ${upcoming && canSchedule ? btn('Mark completed', { variant: 'outline', size: 'sm', icon: 'check', attrs: html`data-complete="${iv.id}"` }) : ''}
          ${upcoming && canSchedule ? btn('Cancel interview', { variant: 'ghost', size: 'sm', icon: 'circle-x', attrs: html`data-cancel="${iv.id}"` }) : ''}
          ${btn('Calendar file', { variant: 'ghost', size: 'sm', icon: 'download', attrs: html`data-ics="${iv.id}"` })}</div>
        <details class="mt-4" ${iv.feedback.length ? 'open' : ''}><summary>Feedback (${iv.feedback.length})</summary><div class="mt-2">${feedbackList(iv.feedback)}</div></details>
      </article>`
    })}</div>`)
  }
  const find = (id) => items.find((x) => String(x.id) === String(id))
  const changed = () => { load(); onChange?.() }
  on(container, 'click', '[data-feedback]', (e, b) => {
    const iv = find(b.dataset.feedback)
    feedbackForm({ interview: iv, mine: iv.feedback.find((f) => f.reviewer?.id === me?.id), onDone: changed })
  })
  on(container, 'click', '[data-reschedule]', (e, b) => scheduleInterview({ interview: find(b.dataset.reschedule), onDone: changed }))
  on(container, 'click', '[data-complete]', (e, b) => withBusy(b, async () => {
    try { await api.patch(`${R}/interviews/${b.dataset.complete}`, { status: 'completed', send_invite: false }); toast.success('Interview marked as completed'); changed() } catch (err) { toast.error('Could not update', err.message) }
  }))
  on(container, 'click', '[data-cancel]', async (e, b) => {
    if (!(await confirmDialog({ title: 'Cancel this interview?', description: 'The candidate and panel get a cancellation email with an updated calendar file.', confirmLabel: 'Cancel interview', danger: true }))) return
    try { await api.patch(`${R}/interviews/${b.dataset.cancel}`, { status: 'cancelled', send_invite: true }); toast.success('Interview cancelled'); changed() } catch (err) { toast.error('Could not cancel', err.message) }
  })
  on(container, 'click', '[data-ics]', async (e, b) => {
    download(`${R}/interviews/${b.dataset.ics}/ics`, `interview-${b.dataset.ics}.ics`).catch((err) => toast.error('Download failed', err.message))
  })
  await load()
  return { reload: load }
}
