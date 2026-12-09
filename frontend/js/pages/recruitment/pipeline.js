/**
 * Hiring pipeline: Applied -> Screened -> Interview -> Offer -> Joined / Rejected.
 * Drag and drop, or focus a card and use Space + arrow keys. Every move is saved
 * through the API with stage history; a failed move snaps back.
 */
import { api } from '../../api.js'
import { $, html, render } from '../../dom.js'
import { formatNumber, timeAgo } from '../../format.js'
import { alertBox, badge, emptyState, kanban, scoreMeter, skeletonRows, stars } from '../../ui.js'
import { R, STAGES, can, heading, openJobs, years } from './common.js'
import { moveApplication } from './dialogs.js'

export async function pipelinePage(main, params, query = {}) {
  render(main, html`${heading('Hiring pipeline', can('update')
    ? 'Drag cards between stages, or focus a card and press Space, then the arrow keys and Space again to drop.'
    : 'Where every candidate is in the hiring process.', '', '#/recruitment/pipeline')}
    <div class="toolbar mb-4"><label class="field-label" for="pipe-job">Job</label>
      <select class="select" id="pipe-job" data-job><option value="">All open jobs</option></select>
      <span class="muted text-xs grow" data-summary aria-live="polite"></span></div>
    <div data-board>${skeletonRows(4, 'sk-block')}</div>`)

  const select = $('[data-job]', main)
  const jobs = await openJobs().catch(() => [])
  for (const j of jobs) select.add(new Option(`${j.title} (${j.code})`, j.id))
  if (query.job) select.value = query.job

  const load = async () => {
    const board = $('[data-board]', main)
    if (!board) return
    let data
    try { data = await api.get(`${R}/pipeline`, { job_id: select.value || null }) } catch (err) {
      render(board, alertBox('error', 'Pipeline unavailable', err.message))
      return
    }
    const apps = data.applications
    $('[data-summary]', main).textContent = data.total > apps.length ? `Latest ${apps.length} of ${formatNumber(data.total)} candidates. Choose a job to see fewer.` : `${apps.length} candidate${apps.length === 1 ? '' : 's'}`
    if (!apps.length) {
      render(board, emptyState({ icon: 'kanban', title: 'No candidates in the pipeline', description: 'Add candidates to an open job to see them here.' }))
      return
    }
    const dots = Object.fromEntries(STAGES.map((s) => [s.id, s.dot]))
    render(board, html`<div data-kanban></div>`) // fresh element: kanban() binds its own listeners
    kanban($('[data-kanban]', board), {
      readOnly: !can('update'),
      columns: data.stages.map((s) => ({ id: s.id, title: s.label, dot: dots[s.id] })),
      items: apps.map((a) => ({ id: a.id, column: a.stage, title: a.candidate.full_name, app: a })),
      cardHref: (it) => `#/recruitment/candidates/${it.app.candidate.id}`,
      renderCard: (it) => {
        const a = it.app
        return html`<div class="pipeline-card"><p class="bold truncate">${a.candidate.full_name}</p>
          <p class="muted text-xs truncate">${a.job.title}${select.value ? '' : html` · <span class="mono">${a.job.code}</span>`}</p>
          <p class="muted text-xs truncate">${a.candidate.current_title || 'Title not stated'} · ${years(a.candidate.total_experience)}</p>
          <div class="card-meta">${scoreMeter(a.score)}</div>
          <div class="card-meta">${a.feedback_avg != null ? stars(a.feedback_avg) : ''}
            ${a.has_accepted_offer ? badge('Offer accepted', 'success') : ''}
            <span class="muted text-xs">${timeAgo(a.stage_changed_at)}</span></div></div>`
      },
      onMove: async (item, stage) => {
        const updated = await moveApplication(item.app, stage)
        if (!updated) return false
        item.app = updated
        return true
      },
    })
  }
  select.addEventListener('change', load)
  await load()
}
