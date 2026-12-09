/** Grievances (6.3): log (optionally anonymously) with an AI-suggested category and priority; HR triages and resolves. */
import { api } from '../../api.js'
import { $, debounce, formData, html, on, render } from '../../dom.js'
import { formatDateTime } from '../../format.js'
import { alertBox, badge, btn, emptyState, field, ico, openDrawer, setFieldErrors, skeletonRows, tabs, timeline, toast, withBusy } from '../../ui.js'
import { CATEGORIES, R, can, heading, isHR, label, priority, status } from './common.js'

export async function grievancesPage(main) {
  render(main, html`${heading('Grievances', 'Raise a concern safely. You can stay anonymous - HR still can reply to you here.',
    can('create') ? btn('Raise a grievance', { icon: 'megaphone', attrs: 'data-new' }) : '', '#/employee-relations/grievances')}<div data-tabs></div>`)
  const items = [isHR() && { id: 'all', label: 'All grievances', icon: 'list' }, { id: 'mine', label: 'My grievances', icon: 'user' }].filter(Boolean)
  const t = tabs($('[data-tabs]', main), { tabs: items, onChange: (id, panel) => list(panel, id === 'mine') })
  $('[data-new]', main)?.addEventListener('click', () => newForm(() => t.select('mine')))
}

async function list(panel, mine) {
  render(panel, html`${!mine ? html`<div class="toolbar mb-4"><label class="sr-only" for="g-st">Status</label><select class="select" id="g-st" data-st>
      ${[['', 'All'], ['open', 'Open'], ['in_progress', 'In progress'], ['resolved', 'Resolved'], ['closed', 'Closed']].map(([v, l]) => html`<option value="${v}">${l}</option>`)}</select>
    <label class="sr-only" for="g-cat">Category</label><select class="select" id="g-cat" data-cat><option value="">All categories</option>${CATEGORIES.map((c) => html`<option value="${c}">${label(c)}</option>`)}</select></div>` : ''}
    <div data-root>${skeletonRows(3)}</div>`)
  const root = $('[data-root]', panel)
  let rows = []
  const load = async () => {
    try { rows = await api.get(`${R}/grievances`, { mine, status: $('[data-st]', panel)?.value, category: $('[data-cat]', panel)?.value }) } catch (err) { return render(root, alertBox('error', err.message)) }
    render(root, rows.length ? html`<div class="card"><ul class="list-divided">${rows.map((g) => html`<li class="list-row wrap">
        <span class="icon-tile tone-${g.priority === 'high' ? 'danger' : g.priority === 'medium' ? 'warning' : 'info'}">${ico('megaphone')}</span>
        <div class="flex-1 min-w-0"><p class="bold">${g.subject} <span class="mono muted">${g.reference}</span></p>
          <p class="muted text-xs">${label(g.category)} · ${formatDateTime(g.created_at)}${g.anonymous ? ' · anonymous' : g.employee ? ` · ${g.employee.full_name}` : ''}${g.classified_by ? ` · ${g.classified_by === 'hr' ? 'set by HR' : g.classified_by === 'model' ? `AI ${Math.round(g.confidence * 100)}%` : 'keyword rules'}` : ''}</p></div>
        ${priority(g.priority)}${status(g.status)}${btn(`Open ${g.reference}`, { variant: 'ghost', size: 'sm', icon: 'eye', iconOnly: true, attrs: `data-open="${g.id}"` })}</li>`)}</ul></div>`
      : html`<div class="card">${emptyState({ icon: 'megaphone', title: mine ? 'You have not raised any grievances' : 'No grievances', description: mine ? 'If something is wrong at work, raise it here.' : 'Nothing matches the filters.', compact: true })}</div>`)
  }
  panel.querySelectorAll('[data-st], [data-cat]').forEach((s) => s.addEventListener('change', load))
  on(root, 'click', '[data-open]', (e, b) => detail(rows.find((g) => String(g.id) === b.dataset.open), load))
  load()
}

function newForm(done) {
  const d = openDrawer({ title: 'Raise a grievance', description: 'HR reviews every grievance. The category and priority are suggested automatically and HR can change them.',
    body: html`<form id="g-form" class="stack" novalidate>${field({ label: 'Subject', name: 'subject', required: true, attrs: 'maxlength="200"' })}
      ${field({ label: 'What happened?', name: 'description', type: 'textarea', required: true, attrs: 'rows="6"', hint: 'Dates, places and people involved help HR act quickly.' })}
      <div data-suggest aria-live="polite"></div>
      <label class="check-inline"><input type="checkbox" class="checkbox" name="anonymous"> Submit anonymously (HR won't see your name; you can still follow it here)</label><div data-error></div></form>`,
    footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Submit grievance', { type: 'submit', icon: 'send', attrs: 'form="g-form"' })}` })
  const form = $('#g-form', d.body)
  const suggest = debounce(async () => {
    const v = formData(form)
    const text = `${v.subject}. ${v.description}`
    if (text.length < 20) return
    try {
      const c = await api.post(`${R}/grievances/classify`, { text })
      render($('[data-suggest]', form), html`<p class="text-sm">${ico('sparkles')} Looks like <strong>${label(c.category)}</strong>, ${priority(c.priority)} priority
        <span class="muted text-xs">(${c.method === 'model' ? `AI, ${Math.round(c.confidence * 100)}% sure` : 'keyword rules'})</span></p>`)
    } catch { /* suggestion only */ }
  }, 600)
  form.addEventListener('input', suggest)
  form.addEventListener('submit', (e) => {
    e.preventDefault()
    const v = formData(form)
    const errors = {}
    if (!v.subject) errors.subject = 'Enter a subject'
    if (!v.description || v.description.length < 10) errors.description = 'Describe what happened (at least 10 characters)'
    if (Object.keys(errors).length) return setFieldErrors(form, errors)
    withBusy($('button[type=submit]', d.el), async () => {
      try { const g = await api.post(`${R}/grievances`, { subject: v.subject, description: v.description, anonymous: form.elements.anonymous.checked }); d.close(); toast.success(`Grievance ${g.reference} submitted`, 'HR has been notified.'); done() } catch (err) { render($('[data-error]', form), alertBox('error', 'Not submitted', err.message)) }
    })
  })
}

function detail(g, done) {
  const hr = isHR() && 'classified_by' in g
  const d = openDrawer({ title: `${g.reference}: ${g.subject}`, body: html`<div class="stack" data-root></div>` })
  const draw = (g2) => {
    render($('[data-root]', d.body), html`<div class="flex wrap gap-2">${status(g2.status)}${priority(g2.priority)}${badge(label(g2.category), 'outline')}${g2.anonymous ? badge('Anonymous', 'info') : ''}</div>
      <p class="pre">${g2.description}</p>
      ${hr ? html`${g2.suggestion?.scores?.length ? html`<p class="muted text-xs">${ico('sparkles')} Classifier: ${g2.suggestion.scores.map((s) => `${label(s.category)} ${Math.round(s.probability * 100)}%`).join(' · ')} (${g2.suggestion.method})</p>` : ''}
        <form class="stack q-card" novalidate data-f><div class="grid-2">
          ${field({ label: 'Category', name: 'category', type: 'select', value: g2.category, options: CATEGORIES.map((c) => ({ value: c, label: label(c) })) })}
          ${field({ label: 'Priority', name: 'priority', type: 'select', value: g2.priority, options: ['high', 'medium', 'low'].map((p) => ({ value: p, label: label(p) })) })}
          ${field({ label: 'Status', name: 'status', type: 'select', value: g2.status, options: ['open', 'in_progress', 'resolved', 'closed'].map((p) => ({ value: p, label: label(p) })) })}</div>
          ${field({ label: 'Resolution', name: 'resolution', type: 'textarea', value: g2.resolution || '', attrs: 'rows="3"', hint: 'Required to resolve. The reporter sees it.' })}
          <div>${btn('Save', { type: 'submit', icon: 'save' })}</div></form>` : g2.resolution ? alertBox('success', 'Resolution', g2.resolution) : ''}
      <section><p class="field-label mb-4">Conversation</p>${timeline(g2.notes.map((n) => ({ title: n.author || 'HR', meta: `${formatDateTime(n.created_at)}${n.internal ? ' · internal' : ''}`, text: n.body, icon: 'message-square', tone: n.internal ? 'warning' : 'info' })), { empty: 'No messages yet.' })}
        <form class="stack-sm mt-4" novalidate data-n>${field({ label: hr ? 'Add a note' : 'Reply to HR', name: 'body', type: 'textarea', attrs: 'rows="2"' })}
          <div class="toolbar">${hr ? html`<label class="check-inline text-sm"><input type="checkbox" class="checkbox" name="internal"> Internal (HR only)</label>` : ''}${btn('Send', { type: 'submit', size: 'sm', icon: 'send' })}</div></form></section>`)
    $('[data-f]', d.body)?.addEventListener('submit', (e) => {
      e.preventDefault()
      const v = formData(e.currentTarget)
      withBusy($('button[type=submit]', e.currentTarget), async () => {
        try { draw(await api.patch(`${R}/grievances/${g.id}`, { category: v.category, priority: v.priority, status: v.status, resolution: v.resolution || null })); toast.success('Grievance updated'); done() } catch (err) { setFieldErrors(e.currentTarget, { resolution: err.message }) }
      })
    })
    $('[data-n]', d.body).addEventListener('submit', (e) => {
      e.preventDefault()
      const f = e.currentTarget
      const body = formData(f).body
      if (!body) return setFieldErrors(f, { body: 'Write a message' })
      withBusy($('button[type=submit]', f), async () => {
        try { draw(await api.post(`${R}/grievances/${g.id}/notes`, { body, internal: Boolean(f.elements.internal?.checked) })); toast.success('Sent') } catch (err) { setFieldErrors(f, { body: err.message }) }
      })
    })
  }
  draw(g)
}
