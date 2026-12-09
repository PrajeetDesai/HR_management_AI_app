/** Formatting helpers (Indian locale). */
const inr = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 0 })
const num = new Intl.NumberFormat('en-IN')

const inrShort = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', notation: 'compact', maximumFractionDigits: 1 })
const num1 = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 1 })

export const formatCurrency = (v) => (v == null || Number.isNaN(Number(v)) ? '—' : inr.format(Number(v)))
export const formatNumber = (v) => (v == null || Number.isNaN(Number(v)) ? '—' : num.format(v))

/** ₹59.8L, ₹4.5Cr */
export const formatCurrencyShort = (v) => (v == null || Number.isNaN(Number(v)) ? '—' : inrShort.format(Number(v)))
/** One value in a named format: number | decimal | percent | percent1 | inr (short) | amount (full rupees) | days | months */
export function formatValue(v, format = 'number') {
  if (v == null || Number.isNaN(Number(v))) return '—'
  const n = Number(v)
  if (format === 'percent') return `${Math.round(n)}%`
  if (format === 'percent1') return `${num1.format(n)}%`
  if (format === 'decimal') return num1.format(n)
  if (format === 'inr') return formatCurrencyShort(n)
  if (format === 'amount') return inr.format(n)
  if (format === 'days' || format === 'months') return `${num1.format(n)} ${format}`
  return num.format(n)
}

export function formatDate(value) {
  if (!value) return '—'
  const d = typeof value === 'string' && value.length === 10 ? new Date(`${value}T00:00:00`) : new Date(value)
  return Number.isNaN(d.getTime()) ? '—' : d.toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: 'numeric' })
}

export function formatDateTime(value) {
  if (!value) return '—'
  return new Date(value).toLocaleString('en-IN', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' })
}

export function timeAgo(value) {
  const s = (Date.now() - new Date(value).getTime()) / 1000
  if (s < 60) return 'just now'
  if (s < 3600) return `${Math.floor(s / 60)}m ago`
  if (s < 86400) return `${Math.floor(s / 3600)}h ago`
  if (s < 604800) return `${Math.floor(s / 86400)}d ago`
  return formatDate(value)
}

export function formatBytes(bytes) {
  if (!bytes) return '0 B'
  const units = ['B', 'KB', 'MB', 'GB']
  const i = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), units.length - 1)
  return `${(bytes / 1024 ** i).toFixed(i ? 1 : 0)} ${units[i]}`
}

export const initials = (name = '') =>
  name.split(/\s+/).filter(Boolean).slice(0, 2).map((p) => p[0].toUpperCase()).join('') || '?'

export const titleCase = (s = '') =>
  String(s).replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase()).replace(/\bHr\b/g, 'HR').replace(/\bAi\b/g, 'AI')

export const todayISO = () => new Date().toISOString().slice(0, 10)
