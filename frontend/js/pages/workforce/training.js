/** Training coordination (4.8) and effectiveness (4.10): calendar, nominations, attendance, pre/post scores, feedback. */
import { api } from '../../api.js'
import { $, formData, html, on, render } from '../../dom.js'
import { formatDateTime } from '../../format.js'
import { alertBox, badge, btn, field, ico, openDrawer, openModal, pagedList, setFieldErrors, stars, toast, withBusy } from '../../ui.js'
import { choosePeople } from '../people.js'
import { toLocalInput, withOffset } from '../recruitment/common.js'
import { W, can, heading } from './common.js'

const STATUS = { planned: ['Planned', 'info'], completed: ['Completed', 'success'], cancelled: ['Cancelled', 'secondary'] }
const NOM = { nominated: ['Nominated', 'outline'], attended: ['Attended', 'success'], absent: ['Absent', 'danger'], withdrawn: ['Withdrawn', 'secondary'] }

export async function trainingPage(main) {
  render(main, html`${heading('Training', 'Training calendar, nominations, attendance and whether it worked.', can('update') ? btn('Schedule training', { icon: 'plus', attrs: 'data-new' }) : '', '#/workforce-planning/training')}
    <div data-list></div>`)
  const paged = pagedList($('[data-list]', main), { pageSize: 10, fetch: (p) => api.get(`${W}/trainings`, p),
    empty: { icon: 'graduation-cap', title: 'No trainings', description: 'Schedule a training and nominate people.' },
    draw: (trainings) => html`<div class="stack">${trainings.map((t) => {
      const e = t.effectiveness
      return html`<section class="card"><div class="card-header"><div><h2 class="card-title">${ico('graduation-cap')} ${t.title}</h2>
          <p class="card-desc">${formatDateTime(t.starts_at)}${t.location ? ` · ${t.location}` : ''}${t.trainer ? ` · ${t.trainer}` : ''}${t.skill ? ` · skill: ${t.skill.name}` : ''} · ${t.seats_taken}/${t.capacity} seats</p></div>
        <span class="toolbar">${badge(...STATUS[t.status], { dot: true })}${t.status === 'planned' && can('create') ? btn('Nominate', { size: 'sm', variant: 'outline', icon: 'user-plus', attrs: `data-nom="${t.id}"` }) : ''}
          ${t.status === 'planned' && can('update') ? btn('Mark completed', { size: 'sm', variant: 'outline', icon: 'check', attrs: `data-done="${t.id}"` }) : ''}</span></div>
        <div class="card-body">${e.assessed || e.avg_feedback ? html`<div class="grid-4 mb-4">
            <div><p class="muted text-xs">Attendance</p><p class="bold">${e.attendance_rate ?? '—'}%</p></div><div><p class="muted text-xs">Score before → after</p><p class="bold">${e.avg_pre ?? '—'} → ${e.avg_post ?? '—'}</p></div>
            <div><p class="muted text-xs">Average gain</p><p class="bold ${e.avg_gain > 0 ? 'text-success' : 'text-danger'}">${e.avg_gain > 0 ? '+' : ''}${e.avg_gain ?? '—'} (${e.improved}/${e.assessed} improved)</p></div>
            <div><p class="muted text-xs">Feedback</p>${e.avg_feedback ? html`${stars(e.avg_feedback)} <span class="text-xs">${e.avg_feedback}</span>` : '—'}</div></div>` : ''}
          ${t.nominations.length ? html`<ul class="list-divided">${t.nominations.map((n) => html`<li class="list-row wrap"><span class="flex-1 min-w-0"><span class="bold">${n.employee.full_name}</span>
              <span class="block muted text-xs">${n.pre_score != null ? `Pre ${n.pre_score} · post ${n.post_score ?? '—'}` : ''}${n.feedback_rating ? ` · feedback ${n.feedback_rating}/5` : ''}${n.feedback_comment ? ` · "${n.feedback_comment}"` : ''}</span></span>
              ${badge(...NOM[n.status], { dot: true })}${can('update') && n.status !== 'withdrawn' ? btn(`Record attendance for ${n.employee.full_name}`, { variant: 'ghost', size: 'sm', icon: 'pencil', iconOnly: true, attrs: `data-n="${n.id}" data-t="${t.id}"` }) : ''}</li>`)}</ul>`
            : html`<p class="muted text-sm">No nominations yet.</p>`}</div></section>`
    })}</div>` })
  const list = paged.root
  const load = () => paged.load()
  $('[data-new]', main)?.addEventListener('click', async () => {
    const catalog = await api.get(`${W}/skills/catalog`)
    const start = new Date(Date.now() + 7 * 864e5)
    start.setHours(10, 0, 0, 0)
    const d = openDrawer({ title: 'Schedule training', body: html`<form id="tr-form" class="stack" novalidate>
      ${field({ label: 'Title', name: 'title', required: true })}<div class="grid-2">${field({ label: 'Start', name: 'starts_at', type: 'datetime-local', value: toLocalInput(start.toISOString()), required: true })}
      ${field({ label: 'Duration (hours)', name: 'duration_hours', type: 'number', value: 4, attrs: 'min="0.5" step="0.5"' })}${field({ label: 'Trainer', name: 'trainer' })}
      ${field({ label: 'Capacity', name: 'capacity', type: 'number', value: 20, attrs: 'min="1"' })}</div>${field({ label: 'Location / link', name: 'location' })}
      ${field({ label: 'Skill it builds', name: 'skill_id', type: 'select', options: [{ value: '', label: 'None' }, ...catalog.map((s) => ({ value: s.id, label: s.name }))] })}
      ${field({ label: 'Description', name: 'description', type: 'textarea', attrs: 'rows="2"' })}<div data-error></div></form>`,
      footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Schedule', { type: 'submit', icon: 'calendar-plus', attrs: 'form="tr-form"' })}` })
    const form = $('#tr-form', d.body)
    form.addEventListener('submit', (e) => {
      e.preventDefault()
      const v = formData(form)
      if (!v.title) return setFieldErrors(form, { title: 'Enter a title' })
      withBusy($('button[type=submit]', d.el), async () => {
        try { await api.post(`${W}/trainings`, { title: v.title, starts_at: withOffset(v.starts_at), duration_hours: Number(v.duration_hours || 2), trainer: v.trainer || null, capacity: Number(v.capacity || 20), location: v.location || null, skill_id: v.skill_id ? Number(v.skill_id) : null, description: v.description || '' }); d.close(); toast.success('Training scheduled'); load() } catch (err) { render($('[data-error]', form), alertBox('error', 'Not saved', err.message)) }
      })
    })
  })
  on(list, 'click', '[data-done]', (e, b) => withBusy(b, async () => { try { await api.post(`${W}/trainings/${b.dataset.done}/status`, { status: 'completed' }); toast.success('Training completed'); load() } catch (err) { toast.error('Not saved', err.message) } }))
  on(list, 'click', '[data-nom]', (e, b) => {
    const t = paged.items().find((x) => String(x.id) === b.dataset.nom)
    const taken = new Set(t.nominations.filter((n) => n.status !== 'withdrawn').map((n) => n.employee.id))
    const m = openModal({ title: `Nominate for ${t.title}`, size: 'lg', description: `${t.capacity - taken.size} seat(s) left. Managers can nominate their team.`, body: html`<form novalidate data-f><div data-people></div></form>`,
      footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Nominate', { icon: 'user-plus', attrs: 'data-go' })}` })
    const people = choosePeople($('[data-people]', m.el), { name: 'emps', legend: 'Employees', skip: (p) => taken.has(p.id) })
    $('[data-f]', m.el).addEventListener('submit', (ev) => ev.preventDefault())
    $('[data-go]', m.el).addEventListener('click', (ev) => withBusy(ev.currentTarget, async () => {
      const ids = people.values()
      if (!ids.length) return setFieldErrors($('[data-f]', m.el), { emps: 'Choose at least one person' })
      try { await api.post(`${W}/trainings/${t.id}/nominate`, { employee_ids: ids }); m.close(); toast.success('Nominated'); load() } catch (err) { setFieldErrors($('[data-f]', m.el), { emps: err.message }) }
    }))
  })
  on(list, 'click', '[data-n]', (e, b) => {
    const n = paged.items().find((x) => String(x.id) === b.dataset.t).nominations.find((x) => String(x.id) === b.dataset.n)
    const m = openModal({ title: `Attendance: ${n.employee.full_name}`, size: 'sm', body: html`<form class="stack" novalidate data-f>
      ${field({ label: 'Status', name: 'status', type: 'select', value: n.status, options: Object.entries(NOM).map(([value, [label]]) => ({ value, label })) })}
      <div class="grid-2">${field({ label: 'Pre-assessment (0-100)', name: 'pre_score', type: 'number', value: n.pre_score ?? '', attrs: 'min="0" max="100"' })}
        ${field({ label: 'Post-assessment (0-100)', name: 'post_score', type: 'number', value: n.post_score ?? '', attrs: 'min="0" max="100"' })}</div>
      ${field({ label: 'Feedback rating', name: 'feedback_rating', type: 'select', value: n.feedback_rating ?? '', options: [{ value: '', label: 'Not given' }, ...[1, 2, 3, 4, 5].map((i) => ({ value: i, label: `${i} / 5` }))] })}
      ${field({ label: 'Feedback', name: 'feedback_comment', value: n.feedback_comment })}</form>`,
      footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Save', { icon: 'save', attrs: 'data-go' })}` })
    $('[data-go]', m.el).addEventListener('click', (ev) => withBusy(ev.currentTarget, async () => {
      const v = formData($('[data-f]', m.el))
      const num = (x) => (x === '' ? null : Number(x))
      try { await api.patch(`${W}/nominations/${n.id}`, { status: v.status, pre_score: num(v.pre_score), post_score: num(v.post_score), feedback_rating: num(v.feedback_rating), feedback_comment: v.feedback_comment || '' }); m.close(); toast.success('Saved'); load() } catch (err) { setFieldErrors($('[data-f]', m.el), { status: err.message }) }
    }))
  })
}
