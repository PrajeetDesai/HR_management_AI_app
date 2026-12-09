/**
 * Tiny DOM helpers - no framework.
 *
 * html`...` builds markup and ESCAPES every interpolated value by default,
 * which protects against XSS. Only values wrapped in raw() (our own trusted
 * markup, e.g. icons or nested html`` results) are inserted unescaped.
 *
 *   el.innerHTML = html`<p>${userInput}</p>`   // safe: userInput is escaped
 */
export class SafeHTML {
  constructor(value) { this.value = value }
  toString() { return this.value }
}

export const raw = (value) => new SafeHTML(String(value ?? ''))

const ESCAPES = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;', '`': '&#96;' }
export const esc = (value) => String(value ?? '').replace(/[&<>"'`]/g, (c) => ESCAPES[c])

function renderValue(v) {
  if (v === null || v === undefined || v === false) return ''
  if (v instanceof SafeHTML) return v.value
  if (Array.isArray(v)) return v.map(renderValue).join('')
  return esc(v)
}

export function html(strings, ...values) {
  let out = strings[0]
  values.forEach((v, i) => { out += renderValue(v) + strings[i + 1] })
  return new SafeHTML(out)
}

/**
 * Replace an element's content with html`` output.
 * A missing element is ignored: that happens when a slow request finishes
 * after the user has already navigated to another page.
 */
export function render(el, content) {
  if (!el) return null
  el.innerHTML = String(content)
  return el
}

/** Create one element from html``. */
export function create(content) {
  const t = document.createElement('template')
  t.innerHTML = String(content).trim()
  return t.content.firstElementChild
}

export const $ = (sel, root = document) => root.querySelector(sel)
export const $$ = (sel, root = document) => [...root.querySelectorAll(sel)]

/** Delegated event listener: on(root, 'click', '[data-action=save]', (e, el) => ...) */
export function on(root, event, selector, handler) {
  const listener = (e) => {
    const target = e.target.closest(selector)
    if (target && root.contains(target)) handler(e, target)
  }
  root.addEventListener(event, listener)
  return () => root.removeEventListener(event, listener)
}

/** Read a <form> into a plain object (trimmed strings). */
export function formData(form) {
  const out = {}
  for (const [k, v] of new FormData(form).entries()) out[k] = typeof v === 'string' ? v.trim() : v
  return out
}

export const prefersReducedMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches

export function debounce(fn, ms = 300) {
  let t
  return (...args) => { clearTimeout(t); t = setTimeout(() => fn(...args), ms) }
}

let idCounter = 0
export const uid = (prefix = 'id') => `${prefix}-${++idCounter}`
