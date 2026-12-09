/** Sign in, forgot password, reset password. */
import { api } from '../api.js'
import { auth } from '../auth.js'
import { theme } from '../theme.js'
import { $, formData, html, on, render } from '../dom.js'
import { titleCase } from '../format.js'
import { icon } from '../icons.js'
import {
  alertBox, avatar, bindPasswordRules, bindPasswordToggles, btn, dropdown, emptyState, field, ico, passwordIsStrong,
  passwordRules, setFieldErrors, toast, withBusy,
} from '../ui.js'

const POINTS = ['Employee records, approvals and documents in one place', 'Role-based access with a full audit trail', 'DPDP-ready consent and data requests']
const EMAIL_RE = /^\S+@\S+\.\S+$/

/** Floating cards on the side panel: a taste of the app. Decorative only. */
const sceneArt = () => html`<div class="auth-art" aria-hidden="true">
  <div class="float-card fc-join">${avatar('Aarav Shah')}<span><b>New joiner</b><small>Engineering · today</small></span><span class="fc-tag">Onboarding</span></div>
  <div class="float-card fc-chart"><span class="fc-label">Headcount growth</span><b class="fc-num">+12%</b>
    <span class="fc-bars">${[1, 2, 3, 4, 5, 6, 7].map(() => html`<i></i>`)}</span></div>
  <div class="float-card fc-ok"><span class="fc-check">${ico('check')}</span><span><b>Leave approved</b><small>2 days · casual leave</small></span></div>
  <div class="fc-team">${['Meera Iyer', 'Kabir Rao', 'Diya Nair', 'Ishaan Das'].map((n) => avatar(n))}<span class="fc-more">+48</span></div>
</div>`

function themeMenu() {
  return html`<div class="dropdown auth-theme" data-theme-menu>
    <button type="button" class="btn btn-ghost btn-icon" data-menu-trigger aria-label="Change theme">${ico('sun', 'icon-lg')}</button>
    <div class="menu hidden" role="menu">${['light', 'dark', 'system'].map((t) =>
      html`<button type="button" class="menu-item" role="menuitem" data-set-theme="${t}">${ico({ light: 'sun', dark: 'moon', system: 'monitor' }[t])}${titleCase(t)}</button>`)}</div></div>`
}

function layout(root, title, subtitle, content) {
  render(root, html`<div class="auth">
    <aside class="auth-aside">
      <div class="flex items-center gap-2"><div class="brand-mark">HR</div><span class="text-lg bold">HR Management System</span></div>
      ${sceneArt()}
      <div><h2>People operations, simplified.</h2><ul class="auth-points stagger">${POINTS.map((p) => html`<li>${ico('circle-check', 'icon-lg')}${p}</li>`)}</ul></div>
      <p class="text-sm">© ${new Date().getFullYear()} HR Management System</p>
    </aside>
    <main class="auth-main" id="main" tabindex="-1">
      ${themeMenu()}
      <div class="auth-card">
        <div class="brand-mark auth-mobile-mark">HR</div>
        <h1>${title}</h1>${subtitle ? html`<p class="muted mt-2">${subtitle}</p>` : ''}
        <div class="mt-6" data-content>${content}</div>
      </div>
    </main></div>`)
  const wrap = $('[data-theme-menu]', root)
  const trigger = $('[data-menu-trigger]', wrap)
  const sync = () => { trigger.innerHTML = icon({ light: 'sun', dark: 'moon', system: 'monitor' }[theme.value], 'icon-lg') }
  sync()
  dropdown(wrap)
  on(wrap, 'click', '[data-set-theme]', (e, b) => { theme.set(b.dataset.setTheme); sync() })
  bindPasswordToggles(root)
  return $('[data-content]', root)
}

export function loginPage(root) {
  const c = layout(root, 'Welcome back', 'Sign in to your HR Management System account', html`
    <form class="stack" novalidate data-login>
      <div data-server-error>${auth.sessionExpired ? alertBox('warning', 'Session expired', 'Please sign in again to continue.') : ''}</div>
      ${field({ label: 'Email', name: 'email', type: 'email', required: true, icon: 'mail', placeholder: 'you@company.com', autocomplete: 'username' })}
      ${field({ label: 'Password', name: 'password', type: 'password', required: true, autocomplete: 'current-password' })}
      <div class="flex justify-end"><a href="#/forgot-password" class="bold">Forgot password?</a></div>
      ${btn('Sign in', { type: 'submit', size: 'lg', icon: 'log-in', block: true })}
    </form>
    <div data-demo></div>`)
  const form = $('[data-login]', c)
  // The demo accounts exist only where sample data is allowed, so they are never shown in production.
  api.get('/health').then(({ environment }) => {
    const box = $('[data-demo]', c)
    if (box && ['development', 'test'].includes(environment)) render(box, html`<div class="demo-box"><p class="bold">Demo accounts (password: Demo@12345!)</p><p>admin@ · hr@ · manager@ · employee@ example.com</p></div>`)
  }).catch(() => {})
  $('[name=email]', form).focus()
  form.addEventListener('submit', async (e) => {
    e.preventDefault()
    const { email, password } = formData(form)
    const errors = {}
    if (!email) errors.email = 'Email is required'
    else if (!EMAIL_RE.test(email)) errors.email = 'Enter a valid email address'
    if (!password) errors.password = 'Password is required'
    setFieldErrors(form, errors)
    if (Object.keys(errors).length) return
    const errorBox = $('[data-server-error]', form)
    await withBusy($('[type=submit]', form), async () => {
      try {
        await auth.login(email, password)
        window.location.hash = '#/'
      } catch (err) {
        render(errorBox, alertBox('error', err.status === 423 ? 'Account locked' : 'Sign-in failed', err.message))
      }
    })
  })
}

export function forgotPasswordPage(root) {
  const c = layout(root, 'Reset your password', "We'll email you a link to choose a new password.", html`
    <form class="stack" novalidate data-forgot>
      ${field({ label: 'Email', name: 'email', type: 'email', required: true, icon: 'mail', autocomplete: 'email' })}
      ${btn('Send reset link', { type: 'submit', size: 'lg', block: true })}
      <a href="#/login" class="flex items-center justify-center gap-1 muted">${ico('arrow-left')} Back to sign in</a>
    </form>`)
  const form = $('[data-forgot]', c)
  form.addEventListener('submit', async (e) => {
    e.preventDefault()
    const { email } = formData(form)
    if (!EMAIL_RE.test(email)) return setFieldErrors(form, { email: 'Enter a valid email address' })
    await withBusy($('[type=submit]', form), async () => {
      try {
        await api.post('/auth/password-reset/request', { email })
        render(c, emptyState({ icon: 'mail-check', title: 'Check your inbox',
          description: `If an account exists for ${email}, a reset link is on its way. It expires in 30 minutes.`,
          action: html`<a class="btn btn-outline" href="#/login">${ico('arrow-left')}Back to sign in</a>` }))
      } catch (err) { setFieldErrors(form, { email: err.message }) }
    })
  })
}

export function resetPasswordPage(root, params, query) {
  if (!query.token) {
    layout(root, 'Invalid link', '', alertBox('error', 'This reset link is missing its token.', html`<a href="#/forgot-password">Request a new link</a>`))
    return
  }
  const c = layout(root, 'Choose a new password', 'Pick a strong password you have not used before.', html`
    <form class="stack" novalidate data-reset>
      <div data-server-error></div>
      ${field({ label: 'New password', name: 'password', type: 'password', required: true, autocomplete: 'new-password' })}
      ${passwordRules()}
      ${field({ label: 'Confirm password', name: 'confirm', type: 'password', required: true, autocomplete: 'new-password' })}
      ${btn('Update password', { type: 'submit', size: 'lg', block: true })}
    </form>`)
  const form = $('[data-reset]', c)
  bindPasswordRules($('[name=password]', form), $('[data-password-rules]', form))
  form.addEventListener('submit', async (e) => {
    e.preventDefault()
    const { password, confirm } = formData(form)
    const errors = {}
    if (!passwordIsStrong(password)) errors.password = 'Password does not meet all requirements'
    if (password !== confirm) errors.confirm = 'Passwords do not match'
    setFieldErrors(form, errors)
    if (Object.keys(errors).length) return
    await withBusy($('[type=submit]', form), async () => {
      try {
        await api.post('/auth/password-reset/confirm', { token: query.token, new_password: password })
        toast.success('Password updated', 'Sign in with your new password.')
        window.location.hash = '#/login'
      } catch (err) { render($('[data-server-error]', form), alertBox('error', err.message)) }
    })
  })
}

