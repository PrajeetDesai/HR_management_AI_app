/**
 * Application entry point: routes, guards and page rendering.
 * Plain ES modules - the browser loads them directly, no build step.
 */
import { ApiError, reportError, updateReady } from './api.js'
import { auth } from './auth.js'
import { theme } from './theme.js'
import { $, html, render } from './dom.js'
import { addRoute, match, parseHash, runCleanup } from './router.js'
import { paletteOptions, renderShell, setActiveNav, stopShell } from './layout.js'
import { bindPaletteKeys } from './palette.js'
import { initFx } from './fx.js'
import { btn, destroyCharts, emptyState, ico, showInRow, skeleton, skeletonRows, toast } from './ui.js'
import { forgotPasswordPage, loginPage, resetPasswordPage } from './pages/auth.js'
import { dashboardPage } from './pages/dashboard.js'
import { employeeDetailPage, employeesPage } from './pages/employees.js'
import { approvalsPage } from './pages/approvals.js'
import { notificationsPage } from './pages/notifications.js'
import { privacyPage, settingsPage } from './pages/settings.js'
import { designSystemPage } from './pages/design-system.js'
import { jobsPage } from './pages/recruitment/jobs.js'
import { jobDetailPage } from './pages/recruitment/job-detail.js'
import { candidatesPage } from './pages/recruitment/candidates.js'
import { candidateProfilePage } from './pages/recruitment/candidate-profile.js'
import { pipelinePage } from './pages/recruitment/pipeline.js'
import { vendorsPage } from './pages/recruitment/vendors.js'
import { trackerPage } from './pages/onboarding/tracker.js'
import { joinerPage } from './pages/onboarding/joiner.js'
import { inductionPage } from './pages/onboarding/induction.js'
import { attendancePage } from './pages/payroll/attendance.js'
import { leavePage } from './pages/payroll/leave.js'
import { claimsPage } from './pages/payroll/claims.js'
import { payslipsPage } from './pages/payroll/payslips.js'
import { payrollRunPage, payrollRunsPage } from './pages/payroll/runs.js'
import { rosterPage } from './pages/payroll/roster.js'
import { biometricPage } from './pages/payroll/biometric.js'
import { compliancePage, statutoryPage } from './pages/payroll/compliance.js'
import { workforcePage } from './pages/workforce/overview.js'
import { skillsPage } from './pages/workforce/skills.js'
import { movementsPage } from './pages/workforce/movements.js'
import { trainingPage } from './pages/workforce/training.js'
import { surveysPage } from './pages/relations/surveys.js'
import { grievancesPage } from './pages/relations/grievances.js'
import { appraisalsPage } from './pages/relations/appraisals.js'
import { engagementPage } from './pages/relations/engagement.js'
import { casesPage } from './pages/relations/cases.js'
import { isStaff } from './pages/relations/common.js'
import { exitsPage } from './pages/exit/exits.js'
import { exitDetailPage } from './pages/exit/exit-detail.js'
import { contractorsPage } from './pages/exit/contractors.js'
import { labourLawsPage } from './pages/exit/labour-laws.js'
import { overviewPage as analyticsOverviewPage } from './pages/analytics/overview.js'
import { attritionPage } from './pages/analytics/attrition.js'
import { forecastPage } from './pages/analytics/forecast.js'
import { utilizationPage } from './pages/analytics/utilization.js'
import { costsPage } from './pages/analytics/costs.js'
import { turnaroundPage } from './pages/analytics/turnaround.js'
import { modelsPage } from './pages/analytics/models.js'
import { seesAttrition, seesCosts } from './pages/analytics/common.js'
import { strategicPage } from './pages/strategic.js'

// ---- Routes ---------------------------------------------------------------
// public: true    -> no sign-in needed (guestOnly: redirect signed-in users home)
// module/action   -> permission required; roles -> role required
addRoute({ path: '/login', page: loginPage, public: true, guestOnly: true, title: 'Sign in' })
addRoute({ path: '/forgot-password', page: forgotPasswordPage, public: true, guestOnly: true, title: 'Forgot password' })
addRoute({ path: '/reset-password', page: resetPasswordPage, public: true, title: 'Reset password' })
addRoute({ path: '/', page: dashboardPage, title: 'Dashboard' })
addRoute({ path: '/employees', page: employeesPage, module: 'employees', title: 'Employees' })
addRoute({ path: '/employees/:id', page: employeeDetailPage, module: 'employees', title: 'Employee' })
addRoute({ path: '/approvals', page: approvalsPage, module: 'approvals', title: 'Approvals' })
addRoute({ path: '/approvals/:id', page: approvalsPage, module: 'approvals', title: 'Approvals' })
addRoute({ path: '/notifications', page: notificationsPage, title: 'Notifications' })
addRoute({ path: '/recruitment', page: jobsPage, module: 'recruitment', title: 'Jobs' })
addRoute({ path: '/recruitment/jobs/:id', page: jobDetailPage, module: 'recruitment', title: 'Job detail' })
addRoute({ path: '/recruitment/candidates', page: candidatesPage, module: 'recruitment', title: 'Candidates' })
addRoute({ path: '/recruitment/candidates/:id', page: candidateProfilePage, module: 'recruitment', title: 'Candidate profile' })
addRoute({ path: '/recruitment/pipeline', page: pipelinePage, module: 'recruitment', title: 'Hiring pipeline' })
addRoute({ path: '/recruitment/vendors', page: vendorsPage, module: 'recruitment', title: 'Vendors' })
addRoute({ path: '/onboarding', page: trackerPage, module: 'onboarding', title: 'Onboarding' })
addRoute({ path: '/onboarding/induction', page: inductionPage, module: 'onboarding', title: 'Induction' }) // before /onboarding/:id
addRoute({ path: '/onboarding/:id', page: joinerPage, module: 'onboarding', title: 'Joiner' })
const AP = 'attendance_payroll'
addRoute({ path: '/attendance-payroll', page: attendancePage, module: AP, title: 'Attendance' })
addRoute({ path: '/attendance-payroll/leave', page: leavePage, module: AP, title: 'Leave' })
addRoute({ path: '/attendance-payroll/claims', page: claimsPage, module: AP, title: 'Claims' })
addRoute({ path: '/attendance-payroll/payslips', page: payslipsPage, module: AP, title: 'Payslips' })
addRoute({ path: '/attendance-payroll/payroll', page: payrollRunsPage, module: AP, action: 'update', title: 'Payroll runs' })
addRoute({ path: '/attendance-payroll/payroll/:id', page: payrollRunPage, module: AP, action: 'update', title: 'Payroll run' })
addRoute({ path: '/attendance-payroll/roster', page: rosterPage, module: AP, action: 'update', title: 'Roster' })
addRoute({ path: '/attendance-payroll/biometric', page: biometricPage, module: AP, action: 'update', title: 'Biometric data' })
addRoute({ path: '/compliance-exit', page: compliancePage, module: 'compliance_exit', action: 'export', title: 'Compliance' })
addRoute({ path: '/compliance-exit/statutory', page: statutoryPage, module: 'compliance_exit', action: 'export', title: 'Statutory settings' })
const CE = 'compliance_exit'
addRoute({ path: '/compliance-exit/exits', page: exitsPage, module: CE, title: 'Exits' })
addRoute({ path: '/compliance-exit/exits/:id', page: exitDetailPage, module: CE, title: 'Exit' })
addRoute({ path: '/compliance-exit/contractors', page: contractorsPage, module: CE, action: 'export', title: 'Contractor documents' })
addRoute({ path: '/compliance-exit/labour-laws', page: labourLawsPage, module: CE, action: 'export', title: 'Labour law updates' })
const WF = 'workforce_planning'
const ER = 'employee_relations'
addRoute({ path: '/workforce-planning', page: workforcePage, module: WF, title: 'Workforce planning' })
addRoute({ path: '/workforce-planning/skills', page: skillsPage, module: WF, title: 'Skills & gaps' })
addRoute({ path: '/workforce-planning/movements', page: movementsPage, module: WF, title: 'Movements & bench' })
addRoute({ path: '/workforce-planning/training', page: trainingPage, module: WF, title: 'Training' })
addRoute({ path: '/employee-relations', page: surveysPage, module: ER, title: 'Engagement surveys' })
addRoute({ path: '/employee-relations/grievances', page: grievancesPage, module: ER, title: 'Grievances' })
addRoute({ path: '/employee-relations/appraisals', page: appraisalsPage, module: ER, title: 'Appraisals' })
addRoute({ path: '/employee-relations/engagement', page: engagementPage, module: ER, title: 'Feedback & events' })
addRoute({ path: '/employee-relations/cases', page: casesPage, module: ER, when: isStaff, title: 'Cases' })
addRoute({ path: '/strategic', page: strategicPage, when: () => auth.can(WF) || auth.can(ER, 'update'), title: 'Strategic' })
const AN = 'analytics'
addRoute({ path: '/analytics', page: analyticsOverviewPage, module: AN, title: 'Analytics' })
addRoute({ path: '/analytics/attrition', page: attritionPage, module: AN, when: seesAttrition, title: 'Attrition risk' })
addRoute({ path: '/analytics/forecast', page: forecastPage, module: AN, title: 'Forecast' })
addRoute({ path: '/analytics/utilization', page: utilizationPage, module: AN, title: 'Utilization' })
addRoute({ path: '/analytics/costs', page: costsPage, module: AN, when: seesCosts, title: 'Costs' })
addRoute({ path: '/analytics/turnaround', page: turnaroundPage, module: AN, title: 'Turnaround' })
addRoute({ path: '/analytics/models', page: modelsPage, module: AN, action: 'update', title: 'Models' })
addRoute({ path: '/settings', page: settingsPage, title: 'Settings' })
addRoute({ path: '/privacy', page: privacyPage, module: 'privacy', action: 'approve', title: 'Privacy requests' })
addRoute({ path: '/design-system', page: designSystemPage, roles: ['admin'], title: 'Design system' })

const app = $('#app')
let shellMounted = false

function denied(main) {
  render(main, emptyState({ icon: 'shield-x', title: 'Access denied', description: "You don't have permission to view this page. Contact your administrator if you need access." }))
}
function notFound(main) {
  render(main, html`<div class="full-center">${emptyState({ icon: 'compass', title: 'Page not found', description: "The page you're looking for doesn't exist or has moved.",
    action: html`<a class="btn btn-primary" href="#/">${ico('house')}Go to dashboard</a>` })}</div>`)
}

let navigationId = 0 // increments on every navigation; stale pages can't overwrite newer ones

async function handleRoute() {
  if (updateReady) { window.location.reload(); return } // a newer version of the app was installed (api.js)
  const myNavigation = ++navigationId
  const { path, query } = parseHash()
  const found = match(path)
  document.body.dataset.section = path.split('/')[1] || 'dashboard' // picks the section's photo (modern.css)
  runCleanup()
  destroyCharts()
  document.querySelectorAll('dialog[open]').forEach((d) => d.remove())
  document.body.classList.remove('has-overlay', 'sidebar-open')
  document.querySelector('.sidebar-scrim')?.remove()

  // Public pages (login etc.)
  if (found?.route.public) {
    if (found.route.guestOnly && auth.user) { window.location.hash = '#/'; return }
    shellMounted = false
    stopShell()
    document.title = `${found.route.title} · HR Management System`
    found.route.page(app, found.params, query)
    return
  }
  // Everything else needs a signed-in user
  if (!auth.user) { window.location.hash = '#/login'; return }
  if (!shellMounted) { renderShell(app); shellMounted = true }
  setActiveNav(path)
  // A fresh <main> for every page: listeners a page put on it must not act on the next page.
  const previous = $('#main')
  const main = previous.cloneNode(false)
  const hadFocus = previous.contains(document.activeElement)
  previous.replaceWith(main)
  main.classList.remove('page-enter')
  void main.offsetWidth // restart the entry animation
  main.classList.add('page-enter')
  window.scrollTo(0, 0)

  if (!found) { document.title = 'Not found · HR Management System'; return notFound(main) }
  const { route, params } = found
  document.title = `${route.title} · HR Management System`
  const allowed = (!route.module || auth.can(route.module, route.action)) && (!route.roles || auth.hasRole(...route.roles)) && (!route.when || route.when())
  if (!allowed) return denied(main)
  if (hadFocus) main.focus({ preventScroll: true }) // keyboard users go on from the start of the new page
  const showSection = () => showInRow($('.subnav [aria-current="page"]', main))
  render(main, html`<div class="stack">${skeleton('sk-title')}${skeletonRows(5)}</div>`) // until the page draws itself
  try {
    const page = route.page(main, params, query)
    showSection()
    await page
    showSection()
  } catch (err) {
    if (myNavigation !== navigationId) return // user already moved on - ignore
    if (!(err instanceof ApiError)) { console.error(err); reportError(err) }
    render(main, emptyState({ icon: 'circle-alert', title: 'Something went wrong', description: err instanceof ApiError ? err.message : BROKEN,
      action: btn('Try again', { variant: 'outline', icon: 'refresh-cw', attrs: 'data-again' }) }))
    $('[data-again]', main)?.addEventListener('click', handleRoute)
  }
}

// ---- Errors nobody handled: a friendly message for the user, the details for the server log ----------
const BROKEN = 'This part of the page could not be shown. Reload the page; if it happens again, tell your administrator.'
let lastShown = 0
function unexpected(err, source) {
  if (err instanceof ApiError) return toast.error('That did not work', err.message)
  reportError(err, source)
  if (Date.now() - lastShown < 5000) return undefined // one message, not a pile of them
  lastShown = Date.now()
  return toast.error('Something went wrong', BROKEN)
}
window.addEventListener('unhandledrejection', (e) => { if (e.reason instanceof ApiError) e.preventDefault(); unexpected(e.reason, 'promise') })
window.addEventListener('error', (e) => { if (e.error) unexpected(e.error, `${e.filename}:${e.lineno}`) })

auth.onChange((user) => { if (!user) shellMounted = false })
window.addEventListener('hashchange', handleRoute)

theme.apply()
initFx()
bindPaletteKeys(paletteOptions)
await auth.restore()
handleRoute()
