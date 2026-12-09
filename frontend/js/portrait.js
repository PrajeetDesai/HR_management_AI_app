/**
 * Drawn profile pictures and decorative art, as inline SVG (works offline, no stock photos).
 * portrait(name) always draws the same picture for the same name: a line drawing on a coloured
 * background, so it suggests a person without guessing anyone's skin tone or looks.
 */
const INK = '#163028'
const SETS = [ // [background, clothes]
  ['#c9f2df', '#0a9466'], ['#d4e6ff', '#257de0'], ['#ffe6bf', '#c27c00'],
  ['#ffd9e7', '#d63d7d'], ['#e4ddff', '#6a4ce2'], ['#cdf3f7', '#0e8fa3'],
]
const CROP = 'M20.6 27.5C19.8 17.5 25.5 13 32 13s12.2 4.5 11.4 14.5C41 22.2 37 19.6 32 19.6s-9 2.6-11.4 7.9Z'
const HAIR = [
  CROP,
  'M20.6 28.5C18.6 16.5 27.5 11.6 35 13c6.4 1.2 9.6 6.4 8.4 14.2-3.4-5.7-10-5.8-15.8-8-2.2 3.4-4.8 5.6-7 9.3Z',
  `${CROP}<circle cx="23" cy="21.5" r="4.4"/><circle cx="25.6" cy="16.6" r="4.4"/><circle cx="30.2" cy="14" r="4.4"/><circle cx="35.4" cy="14" r="4.4"/><circle cx="39.8" cy="16.8" r="4.4"/><circle cx="41.8" cy="21.6" r="4.2"/>`,
  `${CROP}<circle cx="32" cy="10.4" r="4.8"/>`,
  'M20 37C16.8 21 23.6 12.6 32 12.6S47.2 21 44 37h-3.4c.8-8.6-1.4-14.6-8.6-15.4-7.2.8-9.4 6.8-8.6 15.4Z',
  'M20.8 26.5 21 19l3.2 2.2 1-6 3.6 3.2L31.4 13l2.8 4.6 3.6-3.6 1.4 5.2 3.6-2 .9 8.8c-3.4-4.4-7.2-6-11.7-6s-8.7 1.6-12.2 6Z',
]

/** A small stable number for a name (FNV-1a). */
export function hashName(name = '') {
  let h = 2166136261
  for (const ch of String(name).trim().toLowerCase()) h = Math.imul(h ^ ch.codePointAt(0), 16777619)
  return h >>> 0
}

/** The inner drawing (viewBox 0 0 64 64), so it can be placed inside other art. */
function portraitShapes(name) {
  const h = hashName(name)
  const [bg, shirt] = SETS[h % SETS.length]
  const hair = HAIR[(h >>> 3) % HAIR.length]
  const eyes = (h >>> 7) % 3 === 0
    ? `<path d="M25.8 29q1.8-1.9 3.6 0M34.6 29q1.8-1.9 3.6 0" fill="none" stroke="${INK}" stroke-width="1.5" stroke-linecap="round"/>`
    : `<circle cx="27.6" cy="28.6" r="1.4" fill="${INK}"/><circle cx="36.4" cy="28.6" r="1.4" fill="${INK}"/>`
  const glasses = (h >>> 10) % 4 === 0
    ? `<g fill="none" stroke="${INK}" stroke-width="1.3"><circle cx="27.6" cy="28.6" r="3.5"/><circle cx="36.4" cy="28.6" r="3.5"/><path d="M31.1 28.4h1.8"/></g>` : ''
  const mouth = (h >>> 12) % 2
    ? `<path d="M28.6 34.2q3.4 3.8 6.8 0Z" fill="#fff" stroke="${INK}" stroke-width="1.4" stroke-linejoin="round"/>`
    : `<path d="M28.8 34.6q3.2 2.6 6.4 0" fill="none" stroke="${INK}" stroke-width="1.6" stroke-linecap="round"/>`
  return `<rect width="64" height="64" fill="${bg}"/>
    <path d="M9 66c0-12.6 9.6-20.6 23-20.6S55 53.4 55 66Z" fill="${shirt}" stroke="${INK}" stroke-width="2"/>
    <path d="M27.4 45.6 32 51.4l4.6-5.8" fill="#fff" stroke="${INK}" stroke-width="1.8" stroke-linejoin="round"/>
    <path d="M27.6 37.5v7.6c2.8 2.4 6 2.4 8.8 0v-7.6" fill="#fff" stroke="${INK}" stroke-width="1.8"/>
    <ellipse cx="21.2" cy="29" rx="2.2" ry="3" fill="#fff" stroke="${INK}" stroke-width="1.6"/>
    <ellipse cx="42.8" cy="29" rx="2.2" ry="3" fill="#fff" stroke="${INK}" stroke-width="1.6"/>
    <ellipse cx="32" cy="27.5" rx="11" ry="12.5" fill="#fff" stroke="${INK}" stroke-width="1.8"/>
    <g fill="${INK}">${hair.startsWith('M') && !hair.includes('<') ? `<path d="${hair}"/>` : hair.replace(/^(M[^<]+)/, '<path d="$1"/>')}</g>
    <circle cx="25.2" cy="32.6" r="1.9" fill="${shirt}" opacity=".28"/><circle cx="38.8" cy="32.6" r="1.9" fill="${shirt}" opacity=".28"/>
    <path d="M25.6 24.6q2-1 4 0M34.4 24.6q2-1 4 0" fill="none" stroke="${INK}" stroke-width="1.3" stroke-linecap="round"/>
    ${eyes}${glasses}
    <path d="M32 29.8q-1.5 2.6.6 3" fill="none" stroke="${INK}" stroke-width="1.3" stroke-linecap="round"/>
    ${mouth}`
}

/** A profile picture for a name, as an SVG string. */
export const portrait = (name = '') =>
  `<svg viewBox="0 0 64 64" focusable="false" aria-hidden="true">${portraitShapes(name)}</svg>`

/** Art for the dashboard banner: a growth chart card, a team and a tick. Decorative. */
export function heroArt(names = ['Aarav Shah', 'Meera Iyer', 'Kabir Rao', 'Diya Nair']) {
  const bars = [26, 38, 30, 48, 40, 58, 52, 72]
  const people = names.slice(0, 4).map((n, i) =>
    `<g transform="translate(${18 + i * 34} 112)"><circle cx="26" cy="26" r="27.5" fill="#fff"/>
      <svg width="52" height="52" viewBox="0 0 64 64"><g clip-path="url(#hero-clip)">${portraitShapes(n)}</g></svg></g>`).join('')
  return `<svg viewBox="0 0 330 180" focusable="false" aria-hidden="true">
    <defs><clipPath id="hero-clip"><circle cx="32" cy="32" r="32"/></clipPath>
      <linearGradient id="hero-bar" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#a7f3d0"/><stop offset="1" stop-color="#34d399" stop-opacity=".55"/></linearGradient></defs>
    <rect x="118" y="10" width="196" height="128" rx="18" fill="#fff" fill-opacity=".12" stroke="#fff" stroke-opacity=".3"/>
    <rect x="136" y="28" width="64" height="8" rx="4" fill="#fff" fill-opacity=".6"/>
    <rect x="136" y="42" width="38" height="6" rx="3" fill="#fff" fill-opacity=".3"/>
    <circle cx="290" cy="34" r="9" fill="none" stroke="#a7f3d0" stroke-width="4" stroke-dasharray="40 57" transform="rotate(-90 290 34)"/>
    ${bars.map((b, i) => `<rect x="${138 + i * 21}" y="${124 - b}" width="13" height="${b}" rx="4" fill="${i === bars.length - 1 ? '#fff' : 'url(#hero-bar)'}"/>`).join('')}
    <polyline points="${bars.map((b, i) => `${144.5 + i * 21},${116 - b}`).join(' ')}" fill="none" stroke="#fff" stroke-width="2.2" stroke-linejoin="round" stroke-linecap="round" stroke-opacity=".9"/>
    ${people}
    <g transform="translate(286 128)"><circle r="17" fill="#34d399" stroke="#fff" stroke-width="3"/><path d="m-7 0 5 5 9-10" fill="none" stroke="#052e21" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/></g>
    <g fill="#fff"><path d="M60 26l3 7 7 3-7 3-3 7-3-7-7-3 7-3Z" opacity=".75"/><path d="M96 66l2 4.5 4.5 2-4.5 2-2 4.5-2-4.5-4.5-2 4.5-2Z" opacity=".55"/>
      <path d="M24 70l1.6 3.4 3.4 1.6-3.4 1.6L24 80l-1.6-3.4-3.4-1.6 3.4-1.6Z" opacity=".5"/></g>
  </svg>`
}
