/**
 * Small interactive touches, all off when the user asks the OS for reduced motion:
 * - a ripple where a button is pressed
 * - a soft light that follows the pointer over cards (--mx / --my)
 * - a gentle 3D tilt on [data-tilt] art
 */
import { prefersReducedMotion } from './dom.js'

let started = false

export function initFx() {
  if (started || prefersReducedMotion()) return
  started = true

  document.addEventListener('pointerdown', (e) => {
    if (e.button !== 0) return
    const b = e.target.closest?.('.btn:not(.btn-link):not(:disabled), .hero-chip')
    if (!b || b.getAttribute('aria-busy') === 'true') return
    // Drawn in its own layer above the button, so the button's own content is never touched.
    const r = b.getBoundingClientRect()
    const d = Math.max(r.width, r.height) * 2.2
    const host = document.createElement('span')
    host.className = 'ripple-host'
    host.setAttribute('aria-hidden', 'true')
    Object.assign(host.style, { left: `${r.left}px`, top: `${r.top}px`, width: `${r.width}px`, height: `${r.height}px`,
      borderRadius: getComputedStyle(b).borderRadius, color: getComputedStyle(b).color })
    const s = document.createElement('span')
    s.className = 'ripple'
    Object.assign(s.style, { width: `${d}px`, height: `${d}px`, left: `${e.clientX - r.left - d / 2}px`, top: `${e.clientY - r.top - d / 2}px` })
    host.appendChild(s)
    const layer = b.closest('dialog[open]') || document.body // an open dialog sits in the top layer
    layer.appendChild(host)
    s.addEventListener('animationend', () => host.remove())
    setTimeout(() => host.remove(), 1000) // in case the animation never ran
  }, { passive: true })

  if (!window.matchMedia('(hover: hover)').matches) return
  let last = null
  let frame = 0
  let tilted = null
  const apply = () => {
    frame = 0
    const t = last.target
    const card = t.closest?.('.card')
    if (card) {
      const r = card.getBoundingClientRect()
      card.style.setProperty('--mx', `${last.clientX - r.left}px`)
      card.style.setProperty('--my', `${last.clientY - r.top}px`)
    }
    const art = t.closest?.('[data-tilt]')
    if (tilted && tilted !== art) { tilted.style.transform = ''; tilted = null }
    if (art) {
      const r = art.getBoundingClientRect()
      const x = (last.clientX - r.left) / r.width - 0.5
      const y = (last.clientY - r.top) / r.height - 0.5
      art.style.transform = `perspective(900px) rotateX(${(-y * 8).toFixed(2)}deg) rotateY(${(x * 10).toFixed(2)}deg) translateZ(0)`
      tilted = art
    }
  }
  document.addEventListener('pointermove', (e) => { last = e; if (!frame) frame = requestAnimationFrame(apply) }, { passive: true })
  document.addEventListener('pointerleave', () => { if (tilted) { tilted.style.transform = ''; tilted = null } })
}
