/** Induction sessions: schedule, invite joiners (calendar invite by email), mark attendance. */
import { api } from '../../api.js'
import { $, formData, html, on, render } from '../../dom.js'
import { formatDateTime } from '../../format.js'
import {
  alertBox, badge, btn, checkboxGroup, checkedValues, confirmDialog, emptyState, field, ico, openDrawer, setFieldErrors, skeletonRows, toast, withBusy,
} from '../../ui.js'
import { toLocalInput, withOffset } from '../recruitment/common.js'
import { O, can, heading, numOrNull, onboardingUsers } from './common.js'

export async function inductionPage(main) {
  render(main, html`${heading('Induction', 'Sessions that welcome new joiners: company, policies, tools. Mark attendance after each one.',
    can('create') ? btn('Schedule session', { icon: 'calendar-plus', attrs: 'data-new' }) : '', '#/onboarding/induction')}
    <div class="toolbar mb-4"><label class="check-inline text-sm"><input type="checkbox" class="checkbox" data-past> Show past sessions</label></div>
    <div data-list>${skeletonRows(3, 'sk-block')}</div>`)
  const list = $('[data-list]', main)
  let sessions = []
  const isPast = (s) => new Date(s.ends_at) < new Date()
  const draw = () => {
    const shown = $('[data-past]', main).checked ? sessions : sessions.filter((s) => !isPast(s))
    if (!shown.length) {
      render(list, html`<div class="card">${emptyState({ icon: 'presentation', title: 'No upcoming sessions', description: 'Schedule an induction session and book new joiners on it.',
        action: can('create') ? btn('Schedule session', { icon: 'calendar-plus', size: 'sm', attrs: 'data-new' }) : '' })}</div>`)
      return
    }
    render(list, html`<div class="stack">${[...shown].sort((a, b) => new Date(a.starts_at) - new Date(b.starts_at)).map((s) => {
      const started = new Date(s.starts_at) <= new Date(Date.now() + 12 * 3600 * 1000)
      return html`<section class="card" data-session="${s.id}"><div class="card-header"><div>
          <h2 class="card-title">${ico('presentation')} ${s.title}</h2>
          <p class="card-desc">${formatDateTime(s.starts_at)} – ${new Date(s.ends_at).toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit' })}${s.location ? ` · ${s.location}` : ''}
            ${s.facilitator ? ` · Facilitator: ${s.facilitator.full_name}` : ''}</p></div>
        <span class="flex gap-2">${isPast(s) ? badge('Past', 'secondary') : badge('Upcoming', 'info')}
          ${can('update') ? btn('Add joiners', { variant: 'outline', size: 'sm', icon: 'user-plus', attrs: html`data-add="${s.id}"` }) : ''}
          ${can('delete') && s.attendees.every((a) => a.attended == null) ? btn(`Delete ${s.title}`, { variant: 'ghost', size: 'sm', icon: 'trash-2', iconOnly: true, attrs: html`data-del="${s.id}"` }) : ''}</span></div>
        <div class="card-body">${s.description ? html`<p class="text-sm mb-4">${s.description}</p>` : ''}
          ${s.attendees.length ? html`<ul class="list-divided">${s.attendees.map((a) => html`<li class="list-row wrap">
            <div class="flex-1 min-w-0"><a class="bold" href="#/onboarding/${a.onboarding_id}">${a.full_name}</a><p class="muted text-xs">${a.designation}</p></div>
            ${can('update') && started ? html`<span class="attendance" role="group" aria-label="Attendance for ${a.full_name}">
              ${btn('Present', { size: 'sm', variant: a.attended === true ? 'success' : 'outline', icon: 'check', attrs: html`data-mark="${s.id}" data-joiner="${a.onboarding_id}" data-value="true" aria-pressed="${String(a.attended === true)}" aria-label="Mark ${a.full_name} present"` })}
              ${btn('Absent', { size: 'sm', variant: a.attended === false ? 'danger' : 'outline', icon: 'x', attrs: html`data-mark="${s.id}" data-joiner="${a.onboarding_id}" data-value="false" aria-pressed="${String(a.attended === false)}" aria-label="Mark ${a.full_name} absent"` })}</span>`
              : a.attended === true ? badge('Attended', 'success', { dot: true }) : a.attended === false ? badge('Absent', 'danger', { dot: true }) : badge('Booked', 'outline')}
            ${can('update') && a.attended == null ? btn(`Remove ${a.full_name}`, { variant: 'ghost', size: 'sm', icon: 'x', iconOnly: true, attrs: html`data-remove="${s.id}" data-joiner="${a.onboarding_id}"` }) : ''}</li>`)}</ul>`
          : html`<p class="muted text-sm">No joiners booked yet.</p>`}</div></section>`
    })}</div>`)
  }
  const load = async () => {
    try { sessions = await api.get(`${O}/induction/sessions`); draw() } catch (err) { render(list, alertBox('error', 'Sessions unavailable', err.message)) }
  }
  const replace = (s) => { sessions = sessions.map((x) => (x.id === s.id ? s : x)); draw() }
  $('[data-past]', main).addEventListener('change', draw)
  on(main, 'click', '[data-new]', () => sessionForm(null, load))
  on(list, 'click', '[data-add]', (e, b) => sessionForm(sessions.find((s) => String(s.id) === b.dataset.add), load))
  on(list, 'click', '[data-mark]', (e, b) => withBusy(b, async () => {
    try { replace(await api.post(`${O}/induction/sessions/${b.dataset.mark}/attendance`, { onboarding_id: Number(b.dataset.joiner), attended: b.dataset.value === 'true' })); toast.success('Attendance saved') } catch (err) { toast.error('Not saved', err.message) }
  }))
  on(list, 'click', '[data-remove]', async (e, b) => {
    try { replace(await api.delete(`${O}/induction/sessions/${b.dataset.remove}/attendees/${b.dataset.joiner}`)) } catch (err) { toast.error('Could not remove', err.message) }
  })
  on(list, 'click', '[data-del]', async (e, b) => {
    if (!(await confirmDialog({ title: 'Delete this session?', description: 'Booked joiners are removed from it.', confirmLabel: 'Delete', danger: true }))) return
    try { await api.delete(`${O}/induction/sessions/${b.dataset.del}`); toast.success('Session deleted'); load() } catch (err) { toast.error('Could not delete', err.message) }
  })
  await load()
}

/** Schedule a new session, or add joiners to an existing one. */
async function sessionForm(session, done) {
  const d = openDrawer({ title: session ? `Add joiners: ${session.title}` : 'Schedule induction session',
    description: 'Booked joiners get an email with a calendar invite (.ics).', body: skeletonRows(5),
    footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn(session ? 'Add joiners' : 'Schedule session', { type: 'submit', icon: 'calendar-plus', attrs: 'form="session-form"' })}` })
  const [joiners, users] = await Promise.all([api.get(O, { status: 'in_progress', page_size: 100 }).then((r) => r.items).catch(() => []), onboardingUsers().catch(() => [])])
  const booked = new Set((session?.attendees || []).map((a) => a.onboarding_id))
  const options = joiners.filter((x) => !booked.has(x.id)).map((x) => ({ value: x.id, label: x.full_name, hint: `${x.designation} · joining ${new Date(x.joining_date).toLocaleDateString('en-IN')}` }))
  const start = new Date()
  start.setDate(start.getDate() + 1)
  start.setHours(10, 0, 0, 0)
  render(d.body, html`<form id="session-form" class="stack" novalidate>
    ${session ? '' : html`${field({ label: 'Title', name: 'title', required: true, placeholder: 'e.g. Welcome & HR policies', attrs: 'maxlength="150"' })}
      <div class="grid-2">${field({ label: 'Start', name: 'starts_at', type: 'datetime-local', required: true, value: toLocalInput(start.toISOString()) })}
        ${field({ label: 'Duration', name: 'duration_minutes', type: 'select', value: 120, options: [60, 90, 120, 180, 240].map((n) => ({ value: n, label: `${n / 60} hour${n === 60 ? '' : 's'}` })) })}
        ${field({ label: 'Room or meeting link', name: 'location', attrs: 'maxlength="300"' })}
        ${field({ label: 'Facilitator', name: 'facilitator_id', type: 'select', options: [{ value: '', label: 'Not set' }, ...users.map((u) => ({ value: u.id, label: u.full_name }))] })}</div>
      ${field({ label: 'Agenda', name: 'description', type: 'textarea', attrs: 'rows="3"' })}`}
    ${options.length ? checkboxGroup({ name: 'joiners', legend: 'Joiners to book', options }) : html`<p class="muted text-sm">No other joiners in progress.</p>`}
    <label class="check-inline"><input type="checkbox" class="checkbox" name="send_invites" checked> Email each joiner a calendar invite</label>
    <div data-error></div></form>`)
  const form = $('#session-form', d.body)
  form.addEventListener('submit', (e) => {
    e.preventDefault()
    setFieldErrors(form, {})
    const v = formData(form)
    const ids = checkedValues(form, 'joiners').map(Number)
    const send = form.elements.send_invites.checked
    withBusy($('button[type=submit]', d.el), async () => {
      try {
        if (session) {
          if (!ids.length) return setFieldErrors(form, { joiners: 'Choose at least one joiner' })
          await api.post(`${O}/induction/sessions/${session.id}/attendees`, { onboarding_ids: ids, send_invites: send })
        } else {
          const errors = {}
          if (!v.title) errors.title = 'Enter a title'
          if (!withOffset(v.starts_at || '')) errors.starts_at = 'Pick the start time'
          if (Object.keys(errors).length) return setFieldErrors(form, errors)
          await api.post(`${O}/induction/sessions`, { title: v.title, starts_at: withOffset(v.starts_at), duration_minutes: Number(v.duration_minutes),
            location: v.location || null, facilitator_id: numOrNull(v.facilitator_id), description: v.description || '', onboarding_ids: ids, send_invites: send })
        }
        d.close()
        toast.success(session ? 'Joiners booked' : 'Session scheduled', ids.length && send ? 'Calendar invites emailed.' : '')
        done?.()
      } catch (err) {
        setFieldErrors(form, err.fields)
        render($('[data-error]', form), alertBox('error', 'Not saved', err.message))
      }
    })
  })
}
