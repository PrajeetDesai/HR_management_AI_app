/** Home dashboard: welcome banner (live clock, quick actions), KPI cards, charts, approvals waiting for me. */
import { api } from '../api.js'
import { auth } from '../auth.js'
import { $, html, raw, render } from '../dom.js'
import { timeAgo, titleCase } from '../format.js'
import { alertBox, animateCounters, btn, chart, emptyState, ico, kpiCard, pageHeader, skeleton, skeletonRows, statusBadge } from '../ui.js'
import { heroArt } from '../portrait.js'

const now = () => `${new Date().toLocaleDateString('en-IN', { weekday: 'long', day: 'numeric', month: 'long' })} · ${new Date().toLocaleTimeString('en-IN', { hour: 'numeric', minute: '2-digit' })}`
import { kpiCards } from './analytics/overview.js'

export async function dashboardPage(main) {
  const hour = new Date().getHours()
  const greeting = hour < 12 ? 'Good morning' : hour < 17 ? 'Good afternoon' : 'Good evening'
  const first = auth.user.full_name.split(' ')[0]

  const kpis = (k = {}, loading = false) => html`
    ${kpiCard({ label: 'Headcount', value: k.headcount, icon: 'users', hint: 'active + notice', href: '#/employees', loading })}
    ${kpiCard({ label: 'Joined this month', value: k.joined_this_month, icon: 'user-plus', tone: 'success', loading })}
    ${kpiCard({ label: 'On notice', value: k.on_notice, icon: 'log-out', tone: 'warning', href: '#/employees?status=notice', loading })}
    ${kpiCard({ label: 'Pending my approval', value: k.pending_approvals, icon: 'square-check', tone: 'info', href: '#/approvals', loading })}`

  const chartCard = (id, title, desc, extra = '') => html`<div class="card ${extra}"><div class="card-header"><div>
    <h2 class="card-title">${title}</h2>${desc ? html`<p class="card-desc">${desc}</p>` : ''}</div></div>
    <div class="card-body" data-chart="${id}">${skeleton('sk-chart')}</div></div>`

  const shortcuts = [
    auth.can('approvals') && html`<a class="hero-chip" href="#/approvals">${ico('square-check')}Review approvals</a>`,
    auth.can('employees') && html`<a class="hero-chip" href="#/employees">${ico('users')}Team directory</a>`,
    auth.can('attendance_payroll') && html`<a class="hero-chip" href="#/attendance-payroll/leave">${ico('calendar-days')}Plan leave</a>`,
  ].filter(Boolean)

  render(main, html`<div class="page-hero hero-rich">
      <div class="hero-copy">
        <p class="hero-date">${ico('calendar-days')}<span data-clock>${now()}</span></p>
        ${pageHeader(`${greeting}, ${first}`, "Here's what's happening across your organisation today.", btn('Refresh', { variant: 'outline', icon: 'refresh-cw', attrs: 'data-refresh' }))}
        <div class="hero-actions"><button type="button" class="hero-chip hero-chip-light" data-open-palette>${ico('search')}Search anything<kbd aria-hidden="true">Ctrl K</kbd></button>${shortcuts}</div>
      </div>
      <div class="hero-art" aria-hidden="true" data-tilt>${raw(heroArt())}</div>
    </div>
    <div data-error></div>
    <div class="grid-4 stagger" data-kpis>${kpis({}, true)}</div>
    ${auth.can('analytics') ? html`<section class="mt-6" data-analytics aria-label="Key analytics"><div class="section-head flex justify-between items-center mb-4"><h2 class="card-title">Key analytics</h2><a class="text-sm bold" href="#/analytics">Open analytics</a></div>
      <div class="kpi-grid" data-analytics-kpis>${['Attrition', 'Utilization', 'Time to hire'].map((label) => kpiCard({ label, loading: true }))}</div></section>` : ''}
    <div class="grid-3 mt-6 stagger">
      ${chartCard('trend', 'Joiners vs exits', 'Last 12 months', 'span-2')}
      ${chartCard('status', 'Workforce status', '')}
      ${chartCard('dept', 'Headcount by department', '', 'span-2')}
      <div class="card"><div class="card-header"><h2 class="card-title">Waiting for you</h2><a href="#/approvals" class="text-sm bold">View all</a></div>
        <div class="card-body" data-inbox>${skeletonRows(3)}</div></div>
    </div>`)

  const loadAnalytics = async () => {
    const box = $('[data-analytics-kpis]', main)
    try { render(box, kpiCards(await api.get('/analytics/kpis'), { short: true })); animateCounters(box) } catch (err) { render(box, alertBox('warning', 'Analytics are not available', err.message)) }
  }
  const load = async () => {
    if (auth.can('analytics')) loadAnalytics()
    try {
      const data = await api.get('/dashboard/summary')
      render($('[data-kpis]', main), kpis(data.kpis))
      animateCounters($('[data-kpis]', main))
      chart($('[data-chart=trend]', main), { type: 'line', title: 'Joiners vs exits', labels: data.trend.labels,
        datasets: [{ label: 'Joined', data: data.trend.joined }, { label: 'Exited', data: data.trend.exited }] })
      chart($('[data-chart=status]', main), { type: 'doughnut', title: 'Workforce status', labels: data.by_status.map((s) => titleCase(s.label)),
        datasets: [{ label: 'Employees', data: data.by_status.map((s) => s.value) }] })
      chart($('[data-chart=dept]', main), { type: 'bar', title: 'Headcount by department', labels: data.by_department.map((d) => d.label),
        datasets: [{ label: 'Employees', data: data.by_department.map((d) => d.value) }] })
    } catch (err) {
      render($('[data-error]', main), html`<div class="mb-6">${alertBox('error', "Couldn't load the dashboard", err.message)}</div>`)
    }
    const inbox = $('[data-inbox]', main)
    if (!auth.can('approvals')) return render(inbox, emptyState({ icon: 'user-check', title: 'All clear', compact: true }))
    try {
      const { items } = await api.get('/approvals/inbox', { page_size: 5 })
      render(inbox, items.length
        ? html`<ul class="stack-sm stagger">${items.map((r) => html`<li><a class="list-row-link" href="#/approvals/${r.id}">
            <span class="min-w-0"><span class="block truncate bold">${r.title}</span><span class="muted text-xs">${timeAgo(r.created_at)}</span></span>
            ${statusBadge(r.status)}</a></li>`)}</ul>`
        : emptyState({ icon: 'user-check', title: 'All clear', description: 'No approvals waiting for you.', compact: true }))
    } catch (err) { render(inbox, alertBox('error', err.message)) }
  }
  const clock = setInterval(() => { const el = $('[data-clock]', main); if (!el?.isConnected) clearInterval(clock); else el.textContent = now() }, 15000)
  $('[data-refresh]', main).addEventListener('click', () => { window.dispatchEvent(new HashChangeEvent('hashchange')) })
  await load()
}
