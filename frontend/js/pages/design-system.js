/** Living style guide: every token and reusable component in one place. */
import { $, html, render } from '../dom.js'
import {
  alertBox, animateCounters, avatar, badge, bindPasswordToggles, btn, chart, checkboxGroup, checklist, checkedValues, chips, confirmDialog, DataTable,
  descriptionList, dropdown, emptyState, factorBars, field, filePicker, fileUpload, filterBar, funnel, heatmap, ico, kanban, kpiCard, monthCalendar, lastMonths, openDrawer, openModal, pageHeader, progressBar,
  ratingInput, riskBadge, scoreMeter, simpleTable, skeleton, stars, statusBadge, stepper, stepsFromIndex, subnav, tabs, tagInput, timeline, toast, withBusy,
} from '../ui.js'

const section = (title, body, desc = '') => html`<section class="stack"><div><h2>${title}</h2>${desc ? html`<p class="muted">${desc}</p>` : ''}</div>${body}</section>`

export function designSystemPage(main) {
  const swatches = [['primary', 'sw-primary'], ['surface', 'sw-surface'], ['success', 'sw-success'], ['warning', 'sw-warning'],
    ['danger', 'sw-danger'], ['info', 'sw-info'], ['text', 'sw-text'], ['muted', 'sw-muted']]
  render(main, html`${pageHeader('Design system', 'Tokens and reusable components. Toggle the theme to check both modes.')}
  <div class="ds-sheet stack-lg">
    ${section('Colour tokens', html`<div class="grid-4">${swatches.map(([n, c]) => html`<div class="card"><div class="swatch ${c}"></div><p class="card-pad text-xs bold">${n}</p></div>`)}</div>`)}
    ${section('Typography', html`<div class="card card-pad stack-sm"><p class="page-title">Display 3xl</p><h1>Heading 2xl</h1><h2>Title lg</h2>
      <p>Body — The quick brown fox jumps over the lazy dog.</p><p class="muted">Muted helper text.</p><p class="mono">Mono — EMP0042</p></div>`)}
    ${section('Buttons', html`<div class="flex wrap gap-2">${btn('Primary', { icon: 'plus' })}${btn('Outline', { variant: 'outline' })}${btn('Ghost', { variant: 'ghost' })}
      ${btn('Delete', { variant: 'danger', icon: 'trash-2' })}${btn('Approve', { variant: 'success', icon: 'check' })}${btn('Link', { variant: 'link' })}
      ${btn('Small', { size: 'sm', variant: 'outline' })}${btn('Disabled', { attrs: 'disabled' })}${btn('Download', { variant: 'outline', icon: 'download', iconOnly: true })}
      ${btn('Click to see loading', { variant: 'outline', attrs: 'data-busy' })}</div>`)}
    ${section('Form controls', html`<form class="card card-pad grid-3" novalidate data-demo-form>
      ${field({ label: 'Text input', name: 'a', hint: 'Helper text', placeholder: 'Type here' })}
      ${field({ label: 'With icon', name: 'b', icon: 'mail', placeholder: 'you@company.com' })}
      ${field({ label: 'Error state', name: 'c', required: true })}
      ${field({ label: 'Password', name: 'd', type: 'password' })}
      ${field({ label: 'Select', name: 'e', type: 'select', options: [{ value: '', label: '— Select —' }, { value: '1', label: 'Option A' }, { value: '2', label: 'Option B' }] })}
      ${field({ label: 'Date picker', name: 'f', type: 'date' })}
      ${field({ label: 'Textarea', name: 'g', type: 'textarea' })}
      <label class="flex items-center gap-2"><input type="checkbox" role="switch" class="switch" checked> Switch</label>
      <label class="flex items-center gap-2"><input type="checkbox" class="checkbox" checked> Checkbox</label></form>`)}
    ${section('Badges, avatars & alerts', html`<div class="flex wrap gap-2 items-center">${['default', 'secondary', 'success', 'warning', 'danger', 'info', 'outline'].map((v) => badge(v, v))}
      ${statusBadge('active')}${statusBadge('pending')}${statusBadge('rejected')}${avatar('Asha Patel', 'sm')}${avatar('Vikram Mehta')}${avatar('Sunita Rao', 'lg')}</div>
      <div class="grid-2">${alertBox('info', 'Information', 'Neutral, helpful context.')}${alertBox('success', 'Saved', 'Your changes were saved.')}
        ${alertBox('warning', 'Heads up', 'This affects 12 employees.')}${alertBox('error', 'Something went wrong', 'Please try again.')}</div>`)}
    ${section('Overlays & feedback', html`<div class="flex wrap gap-2">${btn('Open modal', { variant: 'outline', attrs: 'data-modal' })}${btn('Open drawer', { variant: 'outline', attrs: 'data-drawer' })}
      ${btn('Confirm dialog', { variant: 'outline', attrs: 'data-confirm' })}
      <div class="dropdown" data-dd>${btn('Dropdown', { variant: 'outline', attrs: 'data-menu-trigger' })}<div class="menu align-start hidden" role="menu">
        <button type="button" class="menu-item" role="menuitem">${ico('user')}Profile</button><button type="button" class="menu-item" role="menuitem">${ico('bell')}Notifications</button>
        <div class="menu-sep"></div><button type="button" class="menu-item danger" role="menuitem">${ico('trash-2')}Delete</button></div></div>
      ${btn('Success toast', { variant: 'outline', attrs: 'data-toast="success"' })}${btn('Error toast', { variant: 'outline', attrs: 'data-toast="error"' })}</div>`)}
    ${section('Tabs', html`<div data-demo-tabs></div>`)}
    ${section('KPI cards & charts', html`<div class="grid-4 stagger">${kpiCard({ label: 'Headcount', value: 248, icon: 'users', delta: 4.2, hint: 'vs last month' })}
      ${kpiCard({ label: 'Open roles', value: 17, icon: 'search', tone: 'info' })}${kpiCard({ label: 'Attrition', value: 3, icon: 'inbox', tone: 'warning', delta: -0.8, format: 'percent' })}
      ${kpiCard({ label: 'Loading', icon: 'bell', loading: true })}</div>
      <div class="grid-3">${['bar', 'line', 'doughnut'].map((t) => html`<div class="card"><div class="card-header"><h3 class="card-title">${t}</h3></div><div class="card-body" data-demo-chart="${t}"></div></div>`)}</div>`)}
    ${section('Charts for analytics', html`<div class="grid-2">
      <div class="card"><div class="card-header"><div><h3 class="card-title">Forecast with interval</h3><p class="card-desc">Dashed line, shaded band, data table</p></div></div><div class="card-body" data-demo-chart="forecast"></div></div>
      <div class="card"><div class="card-header"><div><h3 class="card-title">Stacked, currency axis</h3><p class="card-desc">format: 'inr', stacked: true</p></div></div><div class="card-body" data-demo-chart="stacked"></div></div></div>`,
      'chart() options: stacked, format (inr, percent1, days, decimal), dash, band, fixed colours and a "Show data" table.')}
    ${section('Filter bar', html`<div data-demo-filters></div><p class="muted text-xs" data-demo-filter-value></p>`, 'One filter row above the charts it scopes: period presets, dates and selects.')}
    ${section('Risk badges, factor bars & simple table', html`<div class="grid-2"><div class="card card-pad stack"><div class="flex wrap gap-2">${riskBadge('high')}${riskBadge('medium')}${riskBadge('low')}</div>
      ${factorBars([{ text: 'No pay increase for 2 years', value: 0.62 }, { text: 'Engagement score 2.4 of 5', value: 0.35 }, { text: 'Latest rating 4.5 of 5', value: -0.4 }, { text: '6.1 years with the company', value: -0.18 }], { up: 'Raises the risk', down: 'Lowers the risk' })}</div>
      <div class="card">${simpleTable({ caption: 'Demo simple table', columns: [{ header: 'Department', render: (r) => html`<span class="bold">${r.name}</span>` }, { header: 'People', key: 'people', amount: true }], rows: [{ name: 'Engineering', people: 12 }, { name: 'Finance', people: 9 }] })}</div></div>`,
      'riskBadge(), factorBars() for what moves a score, simpleTable() for static rows (stacked cards on phones).')}
    ${section('Data table', html`<div data-demo-table></div>`, 'Client-side sort, search and pagination (server mode also supported).')}
    ${section('Stepper', html`<div class="card card-pad">${stepper(stepsFromIndex(['Details', 'Documents', 'Review', 'Done'], 1), { horizontal: true })}</div>`)}
    ${section('Kanban board', html`<div data-demo-kanban></div>`)}
    ${section('File upload', html`<div data-demo-upload></div>`)}
    ${section('Sub-navigation', html`${subnav([{ href: '#/design-system', label: 'Overview', icon: 'layout-dashboard' }, { href: '#/design-system?demo=details', label: 'Details', icon: 'list' },
      { href: '#/design-system?demo=history', label: 'History', icon: 'history' }], '#/design-system', 'Demo sections')}`, 'Section links inside a module, e.g. Jobs / Candidates / Pipeline / Vendors.')}
    ${section('Scores, ratings & chips', html`<div class="grid-3">
      <div class="card card-pad stack-sm"><p class="field-label">Score meter</p>${[86, 58, 24, null].map((v) => html`<div>${scoreMeter(v)}</div>`)}</div>
      <div class="card card-pad stack-sm"><p class="field-label">Star rating (display)</p>${stars(4.5)}${stars(3)}<form data-demo-rating>${ratingInput({ name: 'demo_rating', label: 'Rating input (1-5)', value: 3 })}</form></div>
      <div class="card card-pad stack-sm"><p class="field-label">Chips</p>${chips(['Python', 'SQL', 'Excel'])}${chips(['Python', 'SQL', 'Docker', 'AWS'], { match: ['Python', 'SQL'], miss: ['Docker'] })}${chips(['A', 'B', 'C', 'D', 'E', 'F'], { limit: 3 })}</div></div>`,
      'Match scores (0-100), interviewer star ratings and skill chips (matched / missing).')}
    ${section('Tag input & checkbox group', html`<div class="grid-2"><div class="card card-pad" data-demo-tags></div>
      <div class="card card-pad">${checkboxGroup({ name: 'demo_panel', legend: 'Interview panel', options: [{ value: 1, label: 'Asha Patel', hint: 'Technical · Tue & Thu', checked: true }, { value: 2, label: 'Vikram Mehta', hint: 'Hiring manager' }, { value: 3, label: 'Sunita Rao', hint: 'HR' }] })}
        <p class="muted text-xs mt-2" data-demo-checked></p></div></div>`)}
    ${section('Timeline & description list', html`<div class="grid-2"><div class="card card-pad">${timeline([
      { title: 'Applied → Screened', meta: 'Priya (HR) · 2 Dec, 10:30', text: 'Strong Python and SQL.', icon: 'arrow-right' },
      { title: 'Interview scheduled', meta: 'Priya (HR) · 3 Dec, 09:00', icon: 'calendar-plus', tone: 'info' },
      { title: 'Rejected', meta: 'Priya (HR) · 6 Dec, 17:10', text: 'Salary expectation above budget', icon: 'user-x', tone: 'danger' }])}</div>
      <div class="card card-pad">${descriptionList([['Email', 'asha@example.com'], ['Experience', '6 yrs'], ['Location', 'Pune'], ['Notice period', null]])}</div></div>`)}
    ${section('Funnel', html`<div class="card card-pad">${funnel([{ label: 'Applied', count: 48 }, { label: 'Screened', count: 22 }, { label: 'Interview', count: 11 }, { label: 'Offer', count: 4 }, { label: 'Joined', count: 2 }], { label: 'Demo funnel' })}</div>`,
      'Horizontal bars scaled to the largest step - no inline styles, so it works under the strict CSP.')}
    ${section('Checklist', html`<div class="card card-pad">${checklist({ name: 'ds-checklist', legend: 'IT clearance', items: [{ text: 'Laptop returned', done: true }, { text: 'Email access disabled', done: false }] })}</div>`,
      'Tick-off list for clearance and handover. Read it back with checklistValues().')}
    ${section('Heatmap', html`<div class="card card-pad">${heatmap({ label: 'Demo skills matrix', columns: ['Python', 'SQL', 'React', 'Excel'],
      rows: [{ label: 'Asha Rao', sub: 'Engineering', values: [5, 4, 2, 3] }, { label: 'Ravi Kumar', sub: 'Finance', values: [1, 3, 0, 5] }],
      legend: ['None', 'Beginner', 'Basic', 'Proficient', 'Advanced', 'Expert'] })}</div>`,
      'Table-based heatmap with 0-5 levels as CSS classes - used by the skills matrix. Values are also printed for screen readers.')}
    ${section('Month calendar', html`<div class="card card-pad">${monthCalendar({ year: 2026, month: 11, label: 'Demo calendar', days: {
      '2026-11-02': { tone: 'success', label: '09:31-18:40' }, '2026-11-03': { tone: 'warning', label: 'Late' }, '2026-11-04': { tone: 'danger', label: 'Absent' },
      '2026-11-05': { tone: 'info', label: 'Leave' }, '2026-11-08': { tone: 'muted', label: 'Off' }, '2026-11-14': { tone: 'primary', label: 'Holiday' } } })}</div>`,
      'Read-only month grid for attendance and leave. Tones are CSS classes; labels hide on phones.')}
    ${section('Progress bar', html`<div class="card card-pad stack-sm">${[0, 43, 86, 100].map((v) => html`<div>${progressBar(v, { label: `Demo progress ${v}%` })}</div>`)}</div>`,
      'Completion of a multi-step process (e.g. onboarding). Turns green at 100%.')}
    ${section('File picker (multiple, uploaded later)', html`<div data-demo-picker></div>`)}
    ${section('Skeletons & empty states', html`<div class="grid-2"><div class="card card-pad stack-sm">${skeleton('sk-title')}${skeleton('sk-line')}${skeleton('sk-line sk-w-75')}${skeleton('sk-block')}</div>
      <div class="card">${emptyState({ icon: 'inbox', title: 'Nothing here yet', description: "When records are added they'll show up here.", action: btn('Add first record', { size: 'sm', icon: 'plus' }) })}</div></div>`)}
    ${section('Cards', html`<div class="grid-3"><div class="card"><div class="card-header"><div><h3 class="card-title">Static card</h3><p class="card-desc">Default surface.</p></div></div></div>
      <div class="card card-interactive" tabindex="0"><div class="card-header"><div><h3 class="card-title">Interactive card</h3><p class="card-desc">Lifts on hover.</p></div></div></div></div>`)}
  </div>`)

  animateCounters(main)
  bindPasswordToggles(main)
  const form = $('[data-demo-form]', main)
  $('[name=c]', form).setAttribute('aria-invalid', 'true')
  const err = $('[data-field=c] .field-error', form)
  err.textContent = 'This field is required'
  err.classList.remove('hidden')

  $('[data-busy]', main).addEventListener('click', (e) => withBusy(e.currentTarget, () => new Promise((r) => setTimeout(r, 1500))))
  $('[data-modal]', main).addEventListener('click', () => openModal({ title: 'Modal title', description: 'Supporting description.',
    body: html`<p>Modals trap focus, close on Esc and return focus to the trigger.</p>`, footer: btn('Done', { attrs: 'data-close' }) }))
  $('[data-drawer]', main).addEventListener('click', () => openDrawer({ title: 'Drawer title', body: html`<p>Drawers slide in from the side and are full width on phones.</p>` }))
  $('[data-confirm]', main).addEventListener('click', async () => toast.info((await confirmDialog({ title: 'Delete record?', description: 'This cannot be undone.', confirmLabel: 'Delete', danger: true })) ? 'Confirmed' : 'Cancelled'))
  dropdown($('[data-dd]', main))
  main.querySelectorAll('[data-toast]').forEach((b) => b.addEventListener('click', () =>
    (b.dataset.toast === 'success' ? toast.success('Saved successfully', 'Employee record updated.') : toast.error('Could not save', 'Check your connection.'))))

  tabs($('[data-demo-tabs]', main), {
    tabs: [{ id: 'one', label: 'First' }, { id: 'two', label: 'Second', count: 3 }, { id: 'three', label: 'Third' }],
    onChange: (id, panel) => render(panel, html`<p class="muted">Content of the ${id} tab. Use the arrow keys to switch tabs.</p>`),
  })
  const labels = ['Jan', 'Feb', 'Mar', 'Apr']
  chart($('[data-demo-chart=bar]', main), { type: 'bar', title: 'Hires', labels, datasets: [{ label: 'Hires', data: [4, 7, 3, 9] }] })
  chart($('[data-demo-chart=line]', main), { type: 'line', title: 'Trend', labels, datasets: [{ label: 'A', data: [2, 5, 4, 8] }, { label: 'B', data: [1, 3, 6, 5] }] })
  chart($('[data-demo-chart=doughnut]', main), { type: 'doughnut', title: 'Status', labels: ['Active', 'Notice', 'Exited'], datasets: [{ label: 'Status', data: [40, 5, 5] }] })
  const ahead = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun']
  chart($('[data-demo-chart=forecast]', main), { type: 'line', title: 'Headcount forecast', labels: ahead, showData: true, datasets: [{ label: 'Headcount', data: [50, 52, 53, null, null, null], color: 1, fill: false },
    { label: 'Forecast', data: [null, null, 53, 54, 55, 56], color: 1, dash: true }, { label: 'High', data: [null, null, 53, 56, 58, 60], color: 1, band: true, noLegend: true }, { label: 'Low', data: [null, null, 53, 52, 52, 52], color: 1, band: true, fill: false, noLegend: true }] })
  chart($('[data-demo-chart=stacked]', main), { title: 'Cost', stacked: true, format: 'inr', labels, showData: true, datasets: [{ label: 'Gross pay', data: [4200000, 4350000, 4300000, 4500000], color: 1 }, { label: 'Employer PF, ESIC', data: [310000, 320000, 318000, 330000], color: 2 }] })
  filterBar($('[data-demo-filters]', main), { value: { ...lastMonths(12), department_id: '' }, selects: [{ name: 'department_id', label: 'Department', all: 'All departments', options: [{ value: 1, label: 'Engineering' }, { value: 2, label: 'Finance' }] }],
    onChange: (v) => { $('[data-demo-filter-value]', main).textContent = JSON.stringify(v) } })
  new DataTable($('[data-demo-table]', main), {
    caption: 'Demo table',
    data: Array.from({ length: 23 }, (_, i) => ({ id: i + 1, name: `Person ${String(i + 1).padStart(2, '0')}`, dept: ['HR', 'Finance', 'Engineering'][i % 3], score: (i * 37) % 100 })),
    columns: [{ key: 'name', header: 'Name', sortable: true }, { key: 'dept', header: 'Department', sortable: true }, { key: 'score', header: 'Score', sortable: true }],
  })
  kanban($('[data-demo-kanban]', main), { columns: [{ id: 'todo', title: 'To do' }, { id: 'doing', title: 'In progress' }, { id: 'done', title: 'Done' }],
    items: [{ id: 1, column: 'todo', title: 'Verify documents' }, { id: 2, column: 'todo', title: 'Issue laptop' }, { id: 3, column: 'doing', title: 'Create email' }] })
  tagInput($('[data-demo-tags]', main), { label: 'Skills', value: ['Python', 'SQL'], suggestions: ['Excel', 'Power BI', 'Docker', 'AWS'] })
  const panelBox = $('[data-field=demo_panel]', main)
  const showChecked = () => { $('[data-demo-checked]', main).textContent = `Selected ids: ${checkedValues(panelBox, 'demo_panel').join(', ') || 'none'}` }
  panelBox.addEventListener('change', showChecked)
  showChecked()
  filePicker($('[data-demo-picker]', main), { accept: ['pdf', 'docx'], multiple: true, maxSizeMB: 10, label: 'Choose resumes' })
  fileUpload($('[data-demo-upload]', main), { accept: ['pdf', 'png', 'jpg'], maxSizeMB: 5,
    onUpload: (file, progress) => new Promise((resolve) => { let p = 0; const t = setInterval(() => { p += 20; progress(p); if (p >= 100) { clearInterval(t); resolve() } }, 150) }) })
}
