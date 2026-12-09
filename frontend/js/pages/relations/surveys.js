/** Engagement surveys (6.1): builder, taking a survey, results with sentiment and topics. */
import { api } from '../../api.js'
import { $, $$, formData, html, on, render } from '../../dom.js'
import { formatDate } from '../../format.js'
import { alertBox, badge, btn, chart, emptyState, field, ico, openDrawer, openModal, setFieldErrors, skeletonRows, toast, withBusy } from '../../ui.js'
import { R, heading, isHR, status } from './common.js'

export async function surveysPage(main) {
  render(main, html`${heading('Engagement surveys', 'Share how work is going. Anonymous surveys never record who answered.', isHR() ? btn('New survey', { icon: 'plus', attrs: 'data-new' }) : '')}
    <div data-list>${skeletonRows(3, 'sk-block')}</div>`)
  const list = $('[data-list]', main)
  let rows = []
  const load = async () => {
    try { rows = await api.get(`${R}/surveys`) } catch (err) { return render(list, alertBox('error', err.message)) }
    render(list, rows.length ? html`<div class="grid-2 stagger">${rows.map((s) => html`<section class="card card-pad stack-sm">
      <div class="offer-head"><h2 class="card-title">${ico('smile')} ${s.title}</h2>${status(s.status)}</div>
      <p class="muted text-sm">${s.description || ''}</p>
      <p class="text-xs muted">${s.questions.length} questions · ${s.responses} responses${s.closes_on ? ` · closes ${formatDate(s.closes_on)}` : ''} ${s.anonymous ? badge('Anonymous', 'info') : ''}</p>
      <div class="toolbar">${s.status === 'open' && !s.responded ? btn('Take survey', { size: 'sm', icon: 'send', attrs: `data-take="${s.id}"` }) : ''}
        ${s.responded ? badge('You answered', 'success', { icon: 'check' }) : ''}
        ${isHR() && s.status === 'draft' ? html`${btn('Edit', { size: 'sm', variant: 'outline', icon: 'pencil', attrs: `data-edit="${s.id}"` })}${btn('Publish', { size: 'sm', icon: 'megaphone', attrs: `data-status="${s.id}" data-to="open"` })}` : ''}
        ${isHR() && s.status === 'open' ? btn('Close', { size: 'sm', variant: 'outline', attrs: `data-status="${s.id}" data-to="closed"` }) : ''}
        ${isHR() && s.status !== 'draft' ? btn('Results', { size: 'sm', variant: 'outline', icon: 'chart-column', attrs: `data-results="${s.id}"` }) : ''}</div></section>`)}</div>`
      : html`<div class="card">${emptyState({ icon: 'smile', title: 'No surveys right now', description: isHR() ? 'Create a survey to hear from employees.' : 'You will be notified when a survey opens.' })}</div>`)
  }
  const find = (id) => rows.find((s) => String(s.id) === String(id))
  $('[data-new]', main)?.addEventListener('click', () => builder(null, load))
  on(list, 'click', '[data-edit]', (e, b) => builder(find(b.dataset.edit), load))
  on(list, 'click', '[data-take]', (e, b) => take(find(b.dataset.take), load))
  on(list, 'click', '[data-results]', (e, b) => results(find(b.dataset.results)))
  on(list, 'click', '[data-status]', (e, b) => withBusy(b, async () => {
    try { await api.post(`${R}/surveys/${b.dataset.status}/status`, { status: b.dataset.to }); toast.success(b.dataset.to === 'open' ? 'Survey published' : 'Survey closed'); load() } catch (err) { toast.error('Not changed', err.message) }
  }))
  load()
}

function builder(s, done) {
  const qs = s ? s.questions.map((q) => ({ ...q })) : [{ text: 'I would recommend this company as a great place to work', kind: 'rating', options: [], required: true },
    { text: 'What should we improve?', kind: 'text', options: [], required: false }]
  const d = openDrawer({ title: s ? 'Edit survey' : 'New survey', body: html`<form id="sv-form" class="stack" novalidate>
    ${field({ label: 'Title', name: 'title', value: s?.title, required: true })}${field({ label: 'Description', name: 'description', type: 'textarea', value: s?.description, attrs: 'rows="2"' })}
    <div class="grid-2">${field({ label: 'Closes on', name: 'closes_on', type: 'date', value: s?.closes_on || '' })}
      <label class="check-inline mt-6"><input type="checkbox" class="checkbox" name="anonymous" ${!s || s.anonymous ? 'checked' : ''}> Anonymous responses</label></div>
    <div><p class="field-label">Questions</p><div data-qs></div>${btn('Add question', { variant: 'outline', size: 'sm', icon: 'plus', attrs: 'data-addq' })}</div><div data-error></div></form>`,
    footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Save survey', { type: 'submit', icon: 'save', attrs: 'form="sv-form"' })}` })
  const form = $('#sv-form', d.body)
  const sync = () => $$('[data-q]', form).forEach((el, i) => {
    qs[i].text = $('[name=qtext]', el).value
    qs[i].kind = $('[name=qkind]', el).value
    qs[i].options = $('[name=qopts]', el).value.split(',').map((x) => x.trim()).filter(Boolean)
    qs[i].required = $('[name=qreq]', el).checked
  })
  const draw = () => render($('[data-qs]', form), html`${qs.map((q, i) => html`<div class="q-card stack-sm" data-q="${i}">
    ${field({ label: `Question ${i + 1}`, name: 'qtext', value: q.text })}
    <div class="grid-2">${field({ label: 'Answer type', name: 'qkind', type: 'select', value: q.kind, options: [{ value: 'rating', label: 'Rating 1-5' }, { value: 'choice', label: 'Multiple choice' }, { value: 'text', label: 'Comment' }] })}
      ${field({ label: 'Options (comma separated, for multiple choice)', name: 'qopts', value: q.options.join(', ') })}</div>
    <div class="toolbar"><label class="check-inline text-sm"><input type="checkbox" class="checkbox" name="qreq" ${q.required ? 'checked' : ''}> Required</label>
      ${btn(`Remove question ${i + 1}`, { variant: 'ghost', size: 'sm', icon: 'trash-2', iconOnly: true, attrs: `data-delq="${i}"` })}</div></div>`)}`)
  draw()
  $('[data-addq]', form).addEventListener('click', () => { sync(); qs.push({ text: '', kind: 'rating', options: [], required: true }); draw() })
  on(form, 'click', '[data-delq]', (e, b) => { sync(); qs.splice(Number(b.dataset.delq), 1); draw() })
  form.addEventListener('submit', (e) => {
    e.preventDefault()
    sync()
    const v = formData(form)
    if (!v.title) return setFieldErrors(form, { title: 'Enter a title' })
    if (!qs.length || qs.some((q) => !q.text)) return render($('[data-error]', form), alertBox('error', 'Every question needs text'))
    const body = { title: v.title, description: v.description || '', anonymous: form.elements.anonymous.checked, closes_on: v.closes_on || null,
      questions: qs.map(({ text, kind, options, required }) => ({ text, kind, options: kind === 'choice' ? options : [], required })) }
    withBusy($('button[type=submit]', d.el), async () => {
      try { s ? await api.put(`${R}/surveys/${s.id}`, body) : await api.post(`${R}/surveys`, body); d.close(); toast.success('Survey saved', 'Publish it when ready.'); done() } catch (err) { render($('[data-error]', form), alertBox('error', 'Not saved', err.message)) }
    })
  })
}

function take(s, done) {
  const m = openModal({ title: s.title, size: 'lg', description: s.anonymous ? 'Anonymous: your name is not stored with your answers.' : 'Your answers are linked to your name.',
    body: html`<form class="stack" novalidate data-f>${s.questions.map((q) => q.kind === 'rating'
      ? html`<fieldset class="field"><legend class="field-label">${q.text}${q.required ? ' *' : ''}</legend><div class="toolbar">${[1, 2, 3, 4, 5].map((n) => html`<label class="check-inline"><input type="radio" name="q${q.id}" value="${n}"> ${n}</label>`)}
        <span class="muted text-xs">1 = strongly disagree, 5 = strongly agree</span></div></fieldset>`
      : q.kind === 'choice' ? field({ label: q.text, name: `q${q.id}`, type: 'select', options: [{ value: '', label: 'Choose' }, ...q.options.map((o) => ({ value: o, label: o }))] })
        : field({ label: q.text, name: `q${q.id}`, type: 'textarea', attrs: 'rows="3" maxlength="2000"' }))}<div data-error></div></form>`,
    footer: html`${btn('Cancel', { variant: 'outline', attrs: 'data-close' })}${btn('Submit answers', { icon: 'send', attrs: 'data-go' })}` })
  $('[data-go]', m.el).addEventListener('click', (e) => withBusy(e.currentTarget, async () => {
    const v = formData($('[data-f]', m.el))
    const answers = {}
    for (const q of s.questions) if (v[`q${q.id}`]) answers[q.id] = q.kind === 'rating' ? Number(v[`q${q.id}`]) : v[`q${q.id}`]
    try { const r = await api.post(`${R}/surveys/${s.id}/responses`, { answers }); m.close(); toast.success('Thank you!', r.detail); done() } catch (err) { render($('[data-error]', m.el), alertBox('error', err.message)) }
  }))
}

async function results(s) {
  const m = openModal({ title: `Results: ${s.title}`, size: 'xl', body: skeletonRows(5) })
  let r
  try { r = await api.get(`${R}/surveys/${s.id}/results`) } catch (err) { return render(m.body, alertBox('error', err.message)) }
  const pct = (n, t) => Math.round((n / Math.max(1, t)) * 20) * 5
  render(m.body, html`<div class="stack"><p class="muted">${r.responses} responses${s.anonymous ? ' · anonymous' : ''}</p>
    ${r.questions.map((q) => html`<section class="q-card"><p class="bold mb-4">${q.text}</p>
      ${q.kind === 'rating' ? html`<p class="text-lg">${q.average ?? '—'} <span class="muted text-sm">/ 5 average from ${q.answered}</span></p><div data-chart="${q.id}"></div>` : ''}
      ${q.kind === 'choice' ? html`<div data-chart="${q.id}"></div>` : ''}
      ${q.kind === 'text' ? html`${q.sentiment.average == null ? html`<p class="muted">No comments.</p>` : html`
        <p class="text-sm">Sentiment: ${q.sentiment.positive} positive · ${q.sentiment.neutral} neutral · ${q.sentiment.negative} negative (average ${q.sentiment.average})</p>
        <div class="sentiment-bar mt-2" role="img" aria-label="${q.sentiment.positive} positive, ${q.sentiment.neutral} neutral, ${q.sentiment.negative} negative">
          <span class="pos pct-${pct(q.sentiment.positive, q.answered)}"></span><span class="neu pct-${pct(q.sentiment.neutral, q.answered)}"></span><span class="neg pct-${pct(q.sentiment.negative, q.answered)}"></span></div>
        ${q.topics.length ? html`<p class="field-label mt-4">Topics</p><p class="chips">${q.topics.map((t) => badge(`${t.term} (${t.mentions})`, t.label === 'positive' ? 'success' : t.label === 'negative' ? 'danger' : 'secondary'))}</p>` : ''}
        <details class="mt-4"><summary>Comments (${q.comments.length})</summary><ul class="reasons mt-2">${q.comments.map((c) => html`<li>${c.text} <span class="muted">(${c.sentiment})</span></li>`)}</ul></details>`}` : ''}</section>`)}
    ${r.departments.length ? html`<section class="q-card"><p class="bold mb-4">By department</p><ul class="list-divided">${r.departments.map((d) => html`<li class="list-row justify-between"><span>${d.department}</span>
      <span>${d.average ?? html`<span class="muted text-xs">Hidden (fewer than ${r.min_group} responses)</span>`}</span></li>`)}</ul></section>` : ''}</div>`)
  for (const q of r.questions) {
    const el = $(`[data-chart="${q.id}"]`, m.body)
    if (el && q.kind === 'rating') chart(el, { type: 'bar', title: q.text, labels: ['1', '2', '3', '4', '5'], datasets: [{ label: 'Answers', data: q.distribution }] })
    if (el && q.kind === 'choice') chart(el, { type: 'doughnut', title: q.text, labels: Object.keys(q.counts), datasets: [{ label: 'Answers', data: Object.values(q.counts) }] })
  }
}
